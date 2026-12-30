<#
.SYNOPSIS
Run one ready ticket through Codex implementation, Claude review, and Codex rework.

.DESCRIPTION
Requires the ticket to be committed on BaseRef under .scratch/<feature>/issues/ or
asset/docs/<section>/P<major>.<minor>任务卡/. The script creates a sibling Git worktree
and codex/<feature>/<NN>-<slug> branch, runs the agents non-interactively, and stops
after Claude approves. The ticket must contain Status: ready-for-agent. It never
merges the branch.

.PARAMETER Ticket
Repository-relative or absolute path to a committed issue file.

.PARAMETER BaseRef
Branch or commit used to create the worktree. Defaults to master.

.PARAMETER MaxRounds
Maximum Codex implementation/review rounds before the run fails. Defaults to 3.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Ticket,

    [string]$BaseRef = 'master',

    [ValidateRange(1, 10)]
    [int]$MaxRounds = 3
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)

function Write-Utf8 {
    param([string]$Path, [string]$Text)
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [IO.File]::WriteAllText($Path, $Text, $encoding)
}

function Invoke-Git {
    param(
        [string[]]$Arguments,
        [switch]$AllowFailure
    )

    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = @(& git @Arguments 2>&1)
        $exitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    $text = (($output | ForEach-Object { $_.ToString() }) -join "`n")
    if ($exitCode -ne 0 -and -not $AllowFailure) {
        throw "git $($Arguments -join ' ') failed with exit code $exitCode`: $text"
    }
    [pscustomobject]@{ ExitCode = $exitCode; Text = $text }
}

function Invoke-AgentCommand {
    param(
        [string]$Executable,
        [string[]]$Arguments,
        [string]$Prompt,
        [string]$LogPath
    )

    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = @($Prompt | & $Executable @Arguments 2>&1)
        $exitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    $text = (($output | ForEach-Object { $_.ToString() }) -join "`n")
    Write-Utf8 -Path $LogPath -Text $text
    if ($text.Length -gt 0) {
        Write-Host $text
    }
    [pscustomobject]@{ ExitCode = $exitCode; Text = $text }
}

function Assert-WorktreeState {
    param(
        [string]$Path,
        [string]$ExpectedBranch,
        [string]$Actor
    )

    $dirty = (Invoke-Git -Arguments @('-C', $Path, 'status', '--porcelain')).Text.Trim()
    if ($dirty.Length -gt 0) {
        throw "$Actor left uncommitted changes:`n$dirty"
    }
    $currentBranch = (Invoke-Git -Arguments @('-C', $Path, 'branch', '--show-current')).Text.Trim()
    if ($currentBranch -ne $ExpectedBranch) {
        throw "$Actor changed the assigned branch: $currentBranch"
    }
}

function Assert-BaseUnchanged {
    param(
        [string]$Repo,
        [string]$Ref,
        [string]$ExpectedCommit
    )

    $current = (Invoke-Git -Arguments @('-C', $Repo, 'rev-parse', '--verify', ($Ref + '^{commit}'))).Text.Trim()
    if ($current -ne $ExpectedCommit) {
        throw "Base ref $Ref moved from $ExpectedCommit to $current"
    }
}

function ConvertTo-NormalizedText {
    param([AllowEmptyString()][string]$Text)
    return $Text.Replace("`r`n", "`n").Replace("`r", "`n")
}

function Get-TicketStatus {
    param([string]$Content)

    $normalized = ConvertTo-NormalizedText -Text $Content
    $header = ($normalized -split '(?m)^##\s+', 2)[0]
    $statusMatches = [regex]::Matches(
        $header,
        '(?im)^\s*(?:\*\*Status:\*\*|\*\*Status\*\*:|Status:)\s*([A-Za-z0-9_-]+)\s*$'
    )
    if ($statusMatches.Count -ne 1) {
        throw "Ticket must contain exactly one current Status line before its first section"
    }
    return $statusMatches[0].Groups[1].Value
}

function Assert-TicketDependenciesReady {
    param(
        [string]$Repo,
        [string]$BaseCommit,
        [string]$RelativeTicket,
        [string]$Content
    )

    $normalized = ConvertTo-NormalizedText -Text $Content
    $header = ($normalized -split '(?m)^##\s+', 2)[0]
    $blocked = [regex]::Match(
        $header,
        '(?im)^\s*(?:\*\*Blocked by\*\*[\s:：]*|Blocked by:[\s]*)(.+?)\s*$'
    )
    if (-not $blocked.Success) {
        return
    }
    $blockedValue = $blocked.Groups[1].Value.Trim()
    if ($blockedValue -match '^(?:无|none)') {
        return
    }

    $ticketDir = $RelativeTicket.Substring(0, $RelativeTicket.LastIndexOf('/'))
    $ids = @(
        [regex]::Matches($blockedValue, '\b\d{2}\b') |
            ForEach-Object { $_.Value } |
            Select-Object -Unique
    )
    if ($ids.Count -eq 0) {
        throw "Blocked by must name at least one ticket number or 无: $RelativeTicket"
    }
    $tree = Invoke-Git -Arguments @(
        '-C', $Repo, 'ls-tree', '--name-only', ("${BaseCommit}:$ticketDir")
    )
    $files = @($tree.Text -split "`n" | Where-Object { $_.Length -gt 0 })
    foreach ($id in $ids) {
        $dependencyName = @(
            $files | Where-Object { $_ -match ('^' + [regex]::Escape($id) + '-.*\.md$') }
        )
        if ($dependencyName.Count -ne 1) {
            throw "Cannot resolve dependency $id for $RelativeTicket on the base ref"
        }
        $dependencyPath = "$ticketDir/$($dependencyName[0])"
        $dependencyContent = (Invoke-Git -Arguments @(
            '-C', $Repo, 'show', ("${BaseCommit}:$dependencyPath")
        )).Text
        $verdicts = [regex]::Matches(
            $dependencyContent,
            '(?im)^\s*Verdict:\s*(APPROVED|CHANGES REQUESTED)\s*$'
        )
        if ($verdicts.Count -eq 0 -or
            $verdicts[$verdicts.Count - 1].Groups[1].Value -ne 'APPROVED') {
            throw "Ticket $RelativeTicket is blocked by $id, which is not approved on the base ref"
        }
    }
}

function Assert-ImplementationReport {
    param(
        [string]$PreviousContent,
        [string]$CurrentContent
    )

    $previous = ConvertTo-NormalizedText -Text $PreviousContent
    $current = ConvertTo-NormalizedText -Text $CurrentContent
    if (-not $current.StartsWith($previous, [StringComparison]::Ordinal)) {
        throw 'Codex rewrote or removed existing ticket content instead of appending a report'
    }
    $added = $current.Substring($previous.Length)
    if ($previous -notmatch '(?m)^##\s+Comments\s*$' -and $added -notmatch '(?m)^##\s+Comments\s*$') {
        throw 'Codex must append the Implementation Report under the ticket Comments section'
    }
    if ($added -notmatch '(?m)^##\s+Implementation Report\b') {
        throw 'Codex did not append an Implementation Report heading'
    }
    foreach ($heading in [regex]::Matches($added, '(?m)^##\s+(.+?)\s*$')) {
        $title = $heading.Groups[1].Value
        if ($title -notmatch '^(?:Comments|Implementation Report\b.*)$') {
            throw "Codex may only append report sections under Comments, found: $title"
        }
    }
    if ($added -match '(?m)^\s*Verdict:') {
        throw 'Codex cannot append or replace a Claude review verdict'
    }

    $requirements = [ordered]@{
        branch = '(?i)(?:branch|分支)'
        commit = '(?i)(?:commit|提交)'
        files = '(?i)(?:changed files|files changed|变更文件|修改文件)'
        commands = '(?i)(?:commands? run|checks? run|执行结果|测试结果|检查记录|验证记录|检查结果|验证结果|运行.*命令)'
        risks = '(?i)(?:deviations?|risks?|open questions?|偏差|风险|待决|未决|边界)'
    }
    foreach ($entry in $requirements.GetEnumerator()) {
        if ($added -notmatch $entry.Value) {
            throw "Implementation Report is missing required evidence: $($entry.Key)"
        }
    }
    foreach ($field in 'Minimality|最小实现', 'Documentation|文档', 'Media|音视频') {
        $lines = [regex]::Matches($added, "(?im)^[ \t]*-[ \t]+(?:$field)[ \t]*[:：](.*)$")
        if ($lines.Count -ne 1 -or
            ($lines[0].Groups[1].Value -replace '^\W*(?:N/?A\b|not applicable\b|none\b|不适用|无\b)') -notmatch '[\p{L}\p{N}]') {
            throw "Implementation Report requires one nonempty $field line; explain any N/A"
        }
    }
}

function Get-ReviewDecision {
    param([string]$Text)

    $normalized = ConvertTo-NormalizedText -Text $Text
    $lines = @($normalized -split "`n")
    $nonempty = @($lines | Where-Object { $_.Trim().Length -gt 0 })
    if ($nonempty.Count -eq 0) {
        throw 'Claude review did not return a structured verdict'
    }
    $last = $nonempty[$nonempty.Count - 1].Trim()
    $declarations = @($lines | Where-Object { $_ -match 'AGENT_LOOP_VERDICT:' })
    if ($declarations.Count -eq 0) {
        throw 'Claude review did not return a structured verdict'
    }
    if ($declarations.Count -ne 1) {
        throw 'Claude review returned multiple or conflicting structured verdicts'
    }
    $lastMatch = [regex]::Match(
        $last,
        '^AGENT_LOOP_VERDICT:\s*(APPROVED|CHANGES_REQUESTED)$'
    )
    if (-not $lastMatch.Success) {
        throw 'Claude review verdict must be one valid standalone marker on the final nonempty line'
    }
    $verdict = $lastMatch.Groups[1].Value

    $beginLines = @($lines | Where-Object { $_ -match 'AGENT_LOOP_BLOCKING_BEGIN' })
    $endLines = @($lines | Where-Object { $_ -match 'AGENT_LOOP_BLOCKING_END' })
    if ($verdict -eq 'APPROVED') {
        if ($beginLines.Count -gt 0 -or $endLines.Count -gt 0) {
            throw 'Claude approved the review while also returning blocking findings'
        }
        return [pscustomobject]@{
            Verdict = $verdict
            BlockingFindings = ''
            NormalizedReview = $normalized
        }
    }

    if ($beginLines.Count -ne 1 -or $endLines.Count -ne 1) {
        throw 'Claude must return exactly one blocking findings block when changes are requested'
    }
    if ($beginLines[0].Trim() -ne 'AGENT_LOOP_BLOCKING_BEGIN' -or
        $endLines[0].Trim() -ne 'AGENT_LOOP_BLOCKING_END') {
        throw 'Claude returned a malformed blocking findings marker'
    }
    $blockingBlocks = [regex]::Matches(
        $normalized,
        '(?ms)^[ \t]*AGENT_LOOP_BLOCKING_BEGIN[ \t]*\n(.*?)^[ \t]*AGENT_LOOP_BLOCKING_END[ \t]*(?:\n|$)'
    )
    if ($blockingBlocks.Count -ne 1) {
        throw 'Claude must return exactly one blocking findings block when changes are requested'
    }
    $blockingFindings = $blockingBlocks[0].Groups[1].Value.Trim()
    if ($blockingFindings.Length -eq 0) {
        throw 'Claude requested changes without blocking findings'
    }
    [pscustomobject]@{
        Verdict = $verdict
        BlockingFindings = $blockingFindings
        NormalizedReview = $normalized
    }
}

function Add-ReviewComment {
    param(
        [string]$Path,
        [int]$Round,
        [string]$ReviewedCommit,
        [string]$Verdict,
        [string]$BlockingFindings
    )

    $text = ConvertTo-NormalizedText -Text ([IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8))
    if ($text -notmatch '(?m)^##\s+Comments\s*$') {
        $text += "`n## Comments`n"
    }
    if (-not $text.EndsWith("`n")) {
        $text += "`n"
    }
    $displayVerdict = $Verdict.Replace('_', ' ')
    $text += "`n## Review — Claude Code (round $Round)`n`nReviewed commit: $ReviewedCommit`nVerdict: $displayVerdict`n"
    if ($Verdict -ne 'APPROVED') {
        $text += "`nBlocking findings:`n`n$BlockingFindings`n"
    }
    Write-Utf8 -Path $Path -Text $text
    return $text
}

$lockStream = $null
$lockPath = $null
$logDir = $null
$result = $null
$exitCode = 0

try {
    $repoCandidate = Split-Path -Parent $PSScriptRoot
    $repoRoot = (Invoke-Git -Arguments @('-C', $repoCandidate, 'rev-parse', '--show-toplevel')).Text.Trim()
    $repoRoot = (Resolve-Path -LiteralPath $repoRoot).Path

    if ([IO.Path]::IsPathRooted($Ticket)) {
        $ticketFull = [IO.Path]::GetFullPath($Ticket)
    } else {
        $ticketFull = [IO.Path]::GetFullPath((Join-Path $repoRoot $Ticket))
    }
    $repoPrefix = $repoRoot.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
    if (-not $ticketFull.StartsWith($repoPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Ticket must be inside the repository: $ticketFull"
    }
    if (-not (Test-Path -LiteralPath $ticketFull -PathType Leaf)) {
        throw "Ticket does not exist: $ticketFull"
    }

    $relativeTicket = $ticketFull.Substring($repoPrefix.Length).Replace('\', '/')
    $scratchMatch = [regex]::Match(
        $relativeTicket,
        '^\.scratch/([A-Za-z0-9][A-Za-z0-9._-]*)/issues/(\d{2})-([A-Za-z0-9][A-Za-z0-9._-]*)\.md$'
    )
    $publishedMatch = [regex]::Match(
        $relativeTicket,
        '^asset/docs/[^/]+/P(\d+)\.(\d+)[^/]*/(\d{2})-([A-Za-z0-9][A-Za-z0-9._-]*)\.md$'
    )
    if ($scratchMatch.Success) {
        $feature = $scratchMatch.Groups[1].Value
        $ticketId = $scratchMatch.Groups[2].Value + '-' + $scratchMatch.Groups[3].Value
    } elseif ($publishedMatch.Success) {
        $feature = 'p' + $publishedMatch.Groups[1].Value + $publishedMatch.Groups[2].Value
        $ticketId = $publishedMatch.Groups[3].Value + '-' + $publishedMatch.Groups[4].Value
    } else {
        throw "Ticket must match .scratch/<feature>/issues/<NN>-<slug>.md or asset/docs/<section>/P<major>.<minor>任务卡/<NN>-<slug>.md: $relativeTicket"
    }
    $branch = "codex/$feature/$ticketId"
    $worktreeName = "codex-$feature-$ticketId"

    $baseResult = Invoke-Git -Arguments @('-C', $repoRoot, 'rev-parse', '--verify', ($BaseRef + '^{commit}'))
    $baseCommit = $baseResult.Text.Trim()
    $ticketInBase = Invoke-Git -Arguments @(
        '-C', $repoRoot, 'cat-file', '-e', ("${baseCommit}:$relativeTicket")
    ) -AllowFailure
    if ($ticketInBase.ExitCode -ne 0) {
        throw "Ticket must be committed on $BaseRef before the loop starts: $relativeTicket"
    }
    $ticketContent = (Invoke-Git -Arguments @(
        '-C', $repoRoot, 'show', ("${baseCommit}:$relativeTicket")
    )).Text
    $ticketStatus = Get-TicketStatus -Content $ticketContent
    if ($ticketStatus -ne 'ready-for-agent') {
        throw "Ticket status must be ready-for-agent: $relativeTicket"
    }
    Assert-TicketDependenciesReady `
        -Repo $repoRoot `
        -BaseCommit $baseCommit `
        -RelativeTicket $relativeTicket `
        -Content $ticketContent

    $codex = (Get-Command codex -ErrorAction Stop).Source
    $claude = (Get-Command claude -ErrorAction Stop).Source
    $branchExists = Invoke-Git -Arguments @(
        '-C', $repoRoot, 'show-ref', '--verify', '--quiet', "refs/heads/$branch"
    ) -AllowFailure
    if ($branchExists.ExitCode -eq 0) {
        throw "Branch already exists: $branch"
    }

    $repoName = [IO.Path]::GetFileName($repoRoot)
    $workspaceRoot = Join-Path (Split-Path -Parent $repoRoot) ($repoName + '-worktrees')
    $worktreePath = Join-Path $workspaceRoot $worktreeName
    if (Test-Path -LiteralPath $worktreePath) {
        throw "Worktree path already exists: $worktreePath"
    }

    if (-not [IO.Directory]::Exists($workspaceRoot)) {
        [void][IO.Directory]::CreateDirectory($workspaceRoot)
    }
    $lockPath = Join-Path $workspaceRoot 'agent-loop.lock'
    try {
        $lockStream = [IO.File]::Open(
            $lockPath,
            [IO.FileMode]::OpenOrCreate,
            [IO.FileAccess]::ReadWrite,
            [IO.FileShare]::None
        )
    } catch {
        throw "Another agent loop appears to be running: $lockPath"
    }

    $runId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + $PID
    $logRoot = Join-Path $workspaceRoot 'agent-logs'
    $featureLogs = Join-Path $logRoot $feature
    $ticketLogs = Join-Path $featureLogs $ticketId
    $logDir = Join-Path $ticketLogs $runId
    [void][IO.Directory]::CreateDirectory($logDir)

    $resultPath = Join-Path $logDir 'result.json'
    $result = [ordered]@{
        status = 'running'
        ticket = $relativeTicket
        base_ref = $BaseRef
        base_commit = $baseCommit
        branch = $branch
        worktree = $worktreePath
        logs = $logDir
        rounds = 0
        reviewed_commit = $null
        head_commit = $null
        verdict = $null
        error = $null
    }
    $result | ConvertTo-Json -Depth 5 | ForEach-Object { Write-Utf8 -Path $resultPath -Text $_ }

    $worktreeAdd = Invoke-Git -Arguments @(
        '-C', $repoRoot, 'worktree', 'add', '-b', $branch, $worktreePath, $baseCommit
    )
    if ($worktreeAdd.Text.Length -gt 0) {
        Write-Host $worktreeAdd.Text
    }

    $implementationPrompt = @'
You are Codex, the implementer for this repository.

Read AGENTS.md, CLAUDE.md, docs/agents/collaboration.md, the ticket, and any documents it references.
Implement only the ticket's acceptance criteria. Run the required checks. Commit all work on the assigned branch and leave the worktree clean.

Ticket: {{TICKET}}
Branch: {{BRANCH}}
Base commit: {{BASE}}
'@
    $implementationPrompt = $implementationPrompt.Replace('{{TICKET}}', $relativeTicket)
    $implementationPrompt = $implementationPrompt.Replace('{{BRANCH}}', $branch)
    $implementationPrompt = $implementationPrompt.Replace('{{BASE}}', $baseCommit)
    $reportPrompt = @'
Do not merge, push, delete branches, modify the base branch, or discard unrelated work.
Commit the smallest necessary code and a minimal diff. Update the relevant docs or document internal usage and verification in the ticket.
Append and commit a fresh ## Implementation Report under ## Comments with branch, commit, changed files, commands run, exact results, deviations, risks and open questions. Include these three single-line bullets with real evidence:
- Minimality: what you reused and why the changes are necessary.
- Documentation: committed doc path or usage and verification instructions.
- Media: for video or audio generation, composition or export, give actual before/after timings, quality and applicable sync results under identical inputs, settings and environment; explain trade-offs. Otherwise write N/A with a reason.
'@
    $reviewPromptTemplate = @'
You are Claude Code, this repository's decision owner and final reviewer.

Review only the committed work in the supplied worktree. Do not edit files, stage, commit, merge, push, delete or change branches.
Use {{BASE}} as the fixed point and {{TICKET}} as the Spec source. Review both Standards and Spec and run:
git diff {{BASE}}...{{HEAD}}
The reviewed commit is {{HEAD}} on branch {{BRANCH}}.
Use the repository's /code-review workflow when available. Report blocking findings. Approve only when both axes pass.
Require the least necessary code and a minimal diff: verify reuse and necessity, reject unrelated refactors or redundant abstractions, not by line count.
Check committed documentation and verify the evidence against the diff. For video or audio generation, composition or export, require actual before/after timings, quality and applicable sync checks with identical inputs, settings and environment. Reject unexplained N/A or speed gained by degrading quality.
If changes are requested, put only the blocking findings between these two lines:
AGENT_LOOP_BLOCKING_BEGIN
AGENT_LOOP_BLOCKING_END
Keep non-blocking suggestions outside that block.
End with one standalone line using exactly one of these markers:
AGENT_LOOP_VERDICT: APPROVED
AGENT_LOOP_VERDICT: CHANGES_REQUESTED

Ticket: {{TICKET}}
Worktree: {{WORKTREE}}
'@

    $previousHead = $baseCommit
    $previousTicketContent = $ticketContent
    $reviewText = ''
    $blockingFindings = ''
    $approved = $false

    for ($round = 1; $round -le $MaxRounds; $round++) {
        $result.rounds = $round
        if ($round -eq 1) {
            $codexPrompt = $implementationPrompt
        } else {
            $codexPrompt = @'
You are Codex, the implementer for this repository.

Claude Code reviewed commit {{PREVIOUS}} and requested changes. Read AGENTS.md, CLAUDE.md, docs/agents/collaboration.md, the ticket, and the review below.
Fix only the blocking findings on the same branch, rerun the required checks, commit the fixes, and leave the worktree clean.

Ticket: {{TICKET}}
Branch: {{BRANCH}}
Base commit: {{BASE}}

Claude review:
{{REVIEW}}
'@
            $codexPrompt = $codexPrompt.Replace('{{PREVIOUS}}', $result.reviewed_commit)
            $codexPrompt = $codexPrompt.Replace('{{TICKET}}', $relativeTicket)
            $codexPrompt = $codexPrompt.Replace('{{BRANCH}}', $branch)
            $codexPrompt = $codexPrompt.Replace('{{BASE}}', $baseCommit)
            $codexPrompt = $codexPrompt.Replace('{{REVIEW}}', $blockingFindings)
        }
        $codexPrompt += "`n`n$reportPrompt"
        Write-Utf8 -Path (Join-Path $logDir "codex-round-$round-prompt.txt") -Text $codexPrompt

        # Linked-worktree Git metadata is outside the workspace; workspace-write blocks commits.
        $codexRun = Invoke-AgentCommand `
            -Executable $codex `
            -Arguments @('exec', '--sandbox', 'danger-full-access', '--color', 'never', '--cd', $worktreePath, '-') `
            -Prompt $codexPrompt `
            -LogPath (Join-Path $logDir "codex-round-$round.log")
        if ($codexRun.ExitCode -ne 0) {
            throw "Codex failed with exit code $($codexRun.ExitCode) in round $round"
        }

        $headCommit = (Invoke-Git -Arguments @('-C', $worktreePath, 'rev-parse', 'HEAD')).Text.Trim()
        if ($headCommit -eq $previousHead) {
            throw "Codex did not create a new commit in round $round"
        }
        $history = Invoke-Git -Arguments @(
            '-C', $repoRoot, 'merge-base', '--is-ancestor', $previousHead, $headCommit
        ) -AllowFailure
        if ($history.ExitCode -ne 0) {
            throw "Codex commit $headCommit is not a descendant of reviewed commit $previousHead"
        }
        Assert-WorktreeState -Path $worktreePath -ExpectedBranch $branch -Actor "Codex in round $round"
        Assert-BaseUnchanged -Repo $repoRoot -Ref $BaseRef -ExpectedCommit $baseCommit

        $ticketPath = Join-Path $worktreePath $relativeTicket.Replace('/', '\')
        $currentTicketContent = [IO.File]::ReadAllText($ticketPath, [Text.Encoding]::UTF8)
        Assert-ImplementationReport `
            -PreviousContent $previousTicketContent `
            -CurrentContent $currentTicketContent
        $result.head_commit = $headCommit

        $reviewPrompt = $reviewPromptTemplate.Replace('{{TICKET}}', $relativeTicket)
        $reviewPrompt = $reviewPrompt.Replace('{{BASE}}', $baseCommit)
        $reviewPrompt = $reviewPrompt.Replace('{{HEAD}}', $headCommit)
        $reviewPrompt = $reviewPrompt.Replace('{{BRANCH}}', $branch)
        $reviewPrompt = $reviewPrompt.Replace('{{WORKTREE}}', $worktreePath)
        Write-Utf8 -Path (Join-Path $logDir "claude-round-$round-prompt.txt") -Text $reviewPrompt

        Push-Location -LiteralPath $worktreePath
        try {
            $reviewRun = Invoke-AgentCommand `
                -Executable $claude `
                -Arguments @('-p', '--permission-mode', 'plan') `
                -Prompt $reviewPrompt `
                -LogPath (Join-Path $logDir "claude-round-$round.log")
        } finally {
            Pop-Location
        }
        if ($reviewRun.ExitCode -ne 0) {
            throw "Claude review failed with exit code $($reviewRun.ExitCode) in round $round"
        }
        $reviewText = $reviewRun.Text
        Write-Utf8 -Path (Join-Path $logDir "review-round-$round.md") -Text $reviewText

        $decision = Get-ReviewDecision -Text $reviewText
        $verdict = $decision.Verdict
        $blockingFindings = $decision.BlockingFindings
        $result.verdict = $verdict

        $reviewedHead = (Invoke-Git -Arguments @('-C', $worktreePath, 'rev-parse', 'HEAD')).Text.Trim()
        if ($reviewedHead -ne $headCommit) {
            throw 'The reviewed commit changed during Claude review'
        }
        Assert-WorktreeState -Path $worktreePath -ExpectedBranch $branch -Actor 'Claude'
        Assert-BaseUnchanged -Repo $repoRoot -Ref $BaseRef -ExpectedCommit $baseCommit

        $result.reviewed_commit = $headCommit
        $expectedTicket = Add-ReviewComment `
            -Path $ticketPath `
            -Round $round `
            -ReviewedCommit $headCommit `
            -Verdict $verdict `
            -BlockingFindings $blockingFindings
        $null = Invoke-Git -Arguments @('-C', $worktreePath, 'add', '--', $relativeTicket)
        $null = Invoke-Git -Arguments @(
            '-C', $worktreePath, 'commit', '-m', "docs: record Claude review round $round"
        )
        $reviewCommit = (Invoke-Git -Arguments @('-C', $worktreePath, 'rev-parse', 'HEAD')).Text.Trim()
        Assert-WorktreeState -Path $worktreePath -ExpectedBranch $branch -Actor 'Review recorder'
        Assert-BaseUnchanged -Repo $repoRoot -Ref $BaseRef -ExpectedCommit $baseCommit
        $parents = (Invoke-Git -Arguments @('-C', $worktreePath, 'show', '-s', '--format=%P', $reviewCommit)).Text
        $otherChanges = Invoke-Git -Arguments @(
            '-C', $worktreePath, 'diff', '--quiet', $headCommit, $reviewCommit, '--', '.', ":(exclude,literal)$relativeTicket"
        ) -AllowFailure
        $previousTicketContent = [IO.File]::ReadAllText($ticketPath, [Text.Encoding]::UTF8)
        if ($parents -ne $headCommit -or $otherChanges.ExitCode -ne 0 -or
            (ConvertTo-NormalizedText $previousTicketContent) -cne $expectedTicket) {
            throw 'The handoff commit must only append the Claude review record'
        }
        $result.head_commit = $reviewCommit
        $previousHead = $reviewCommit

        if ($verdict -eq 'APPROVED') {
            $approved = $true
            break
        }
        Write-Utf8 -Path (Join-Path $logDir "blocking-round-$round.md") -Text $blockingFindings
    }

    if (-not $approved) {
        throw "Claude requested changes after $MaxRounds review round(s)"
    }

    $result.status = 'approved'
    $result | ConvertTo-Json -Depth 5 | ForEach-Object { Write-Utf8 -Path $resultPath -Text $_ }
    Write-Host "Claude approved $($result.reviewed_commit). Handoff: $branch at $($result.head_commit)"
    Write-Host 'Claude must verify both commits before merge, push and remote branch cleanup per docs/agents/collaboration.md.'
    Write-Host "Logs: $logDir"
} catch {
    $message = $_.Exception.Message
    if ($null -ne $result) {
        $result.status = 'failed'
        $result.error = $message
        $resultPath = Join-Path $logDir 'result.json'
        $result | ConvertTo-Json -Depth 5 | ForEach-Object {
            Write-Utf8 -Path $resultPath -Text $_
        }
    }
    [Console]::Error.WriteLine("Agent loop failed: $message")
    $exitCode = 1
} finally {
    if ($null -ne $lockStream) {
        $lockStream.Dispose()
    }
    if ($null -ne $lockPath -and (Test-Path -LiteralPath $lockPath)) {
        Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue
    }
}

exit $exitCode
