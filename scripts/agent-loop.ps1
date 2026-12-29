<#
.SYNOPSIS
Run one ready ticket through Codex implementation, Claude review, and Codex rework.

.DESCRIPTION
Requires the ticket to be committed on BaseRef in the form
.scratch/<feature>/issues/<NN>-<slug>.md. The script creates a sibling Git worktree
and codex/<feature>/<NN>-<slug> branch, runs the agents non-interactively, and stops
after Claude approves. The ticket must contain Status: ready-for-agent. It never
merges the branch.

.PARAMETER Ticket
Repository-relative or absolute path to a committed issue file.

.PARAMETER BaseRef
Branch or commit used to create the worktree. Defaults to main.

.PARAMETER MaxRounds
Maximum Codex implementation/review rounds before the run fails. Defaults to 3.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Ticket,

    [string]$BaseRef = 'main',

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
    $match = [regex]::Match(
        $relativeTicket,
        '^\.scratch/([A-Za-z0-9][A-Za-z0-9._-]*)/issues/(\d{2})-([A-Za-z0-9][A-Za-z0-9._-]*)\.md$'
    )
    if (-not $match.Success) {
        throw "Ticket must match .scratch/<feature>/issues/<NN>-<slug>.md: $relativeTicket"
    }
    $feature = $match.Groups[1].Value
    $ticketId = $match.Groups[2].Value + '-' + $match.Groups[3].Value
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
    if ($ticketContent -notmatch '(?m)^Status:\s*ready-for-agent\s*$') {
        throw "Ticket status must be ready-for-agent: $relativeTicket"
    }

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
Do not merge, do not modify the base branch, and do not discard unrelated work.
Append an Implementation Report under the ticket's Comments section with the branch, commit, changed files, commands run, exact results, deviations, risks, and open questions.

Ticket: {{TICKET}}
Branch: {{BRANCH}}
Base commit: {{BASE}}
'@
    $implementationPrompt = $implementationPrompt.Replace('{{TICKET}}', $relativeTicket)
    $implementationPrompt = $implementationPrompt.Replace('{{BRANCH}}', $branch)
    $implementationPrompt = $implementationPrompt.Replace('{{BASE}}', $baseCommit)
    $reviewPromptTemplate = @'
You are Claude Code, this repository's decision owner and final reviewer.

Review only the committed work in the supplied worktree. Do not edit files, stage, commit, merge, or change branches.
Use {{BASE}} as the fixed point and {{TICKET}} as the Spec source. Review both Standards and Spec and run:
git diff {{BASE}}...{{HEAD}}
The reviewed commit is {{HEAD}} on branch {{BRANCH}}.
Use the repository's /code-review workflow when available. Report blocking findings. Approve only when both axes pass.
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

    $markerPattern = '(?m)^\s*AGENT_LOOP_VERDICT:\s*(APPROVED|CHANGES_REQUESTED)\s*$'
    $previousHead = $baseCommit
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
Do not merge, do not modify the base branch, and do not discard unrelated work.
Append a follow-up Implementation Report under the ticket's Comments section.

Ticket: {{TICKET}}
Branch: {{BRANCH}}
Base commit: {{BASE}}

Claude review:
{{REVIEW}}
'@
            $codexPrompt = $codexPrompt.Replace('{{PREVIOUS}}', $previousHead)
            $codexPrompt = $codexPrompt.Replace('{{TICKET}}', $relativeTicket)
            $codexPrompt = $codexPrompt.Replace('{{BRANCH}}', $branch)
            $codexPrompt = $codexPrompt.Replace('{{BASE}}', $baseCommit)
            $codexPrompt = $codexPrompt.Replace('{{REVIEW}}', $blockingFindings)
        }
        Write-Utf8 -Path (Join-Path $logDir "codex-round-$round-prompt.txt") -Text $codexPrompt

        $codexRun = Invoke-AgentCommand `
            -Executable $codex `
            -Arguments @('exec', '--sandbox', 'workspace-write', '--color', 'never', '--cd', $worktreePath, '-') `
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

        $ticketDiff = (Invoke-Git -Arguments @(
            '-C', $worktreePath, 'diff', '--no-color', $previousHead, $headCommit, '--', $relativeTicket
        )).Text
        if ($ticketDiff -notmatch '(?im)^\+.*\bImplementation Report\b') {
            throw "Codex did not append an Implementation Report in round $round"
        }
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

        $markers = [regex]::Matches($reviewText, $markerPattern)
        if ($markers.Count -eq 0) {
            throw "Claude review did not return a structured verdict in round $round"
        }
        if ($markers.Count -gt 1) {
            throw "Claude review returned multiple structured verdicts in round $round"
        }
        $verdict = $markers[0].Groups[1].Value
        $result.verdict = $verdict

        $reviewedHead = (Invoke-Git -Arguments @('-C', $worktreePath, 'rev-parse', 'HEAD')).Text.Trim()
        if ($reviewedHead -ne $headCommit) {
            throw 'The reviewed commit changed during Claude review'
        }
        Assert-WorktreeState -Path $worktreePath -ExpectedBranch $branch -Actor 'Claude'
        Assert-BaseUnchanged -Repo $repoRoot -Ref $BaseRef -ExpectedCommit $baseCommit

        if ($verdict -eq 'APPROVED') {
            $approved = $true
            break
        }
        $normalizedReview = $reviewText.Replace("`r`n", "`n")
        $blockingBlocks = [regex]::Matches(
            $normalizedReview,
            '(?ms)^[ \t]*AGENT_LOOP_BLOCKING_BEGIN[ \t]*\n(.*?)^[ \t]*AGENT_LOOP_BLOCKING_END[ \t]*(?:\n|$)'
        )
        if ($blockingBlocks.Count -ne 1) {
            throw "Claude must return exactly one blocking findings block when changes are requested"
        }
        $blockingFindings = $blockingBlocks[0].Groups[1].Value.Trim()
        if ($blockingFindings.Length -eq 0) {
            throw "Claude requested changes without blocking findings"
        }
        Write-Utf8 -Path (Join-Path $logDir "blocking-round-$round.md") -Text $blockingFindings
        $previousHead = $headCommit
    }

    if (-not $approved) {
        throw "Claude requested changes after $MaxRounds review round(s)"
    }

    $result.status = 'approved'
    $result | ConvertTo-Json -Depth 5 | ForEach-Object { Write-Utf8 -Path $resultPath -Text $_ }
    Write-Host "Approved: $branch at $($result.head_commit)"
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
