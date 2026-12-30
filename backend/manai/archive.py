"""Portable local projects. Only referenced successful media may enter the queue."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import stat
from tempfile import TemporaryDirectory
import time
from uuid import uuid4
from zipfile import ZipFile, ZipInfo, ZIP_STORED

from .local_images import KEY, validate, validate_video
from .local_voice import SPEAKERS, audio_duration
from .metrics import checksum
from .pipeline import save

MAX_ARCHIVE = 1024**3
MAX_JSON = 12 * 1024**2


def _check(condition, message="项目库格式无效，请使用工作台生成的备份"):
    if not condition:
        raise ValueError(message)


def _references(library, source, *, importing=False):
    """Validate the project graph and remap only identifiers, never user text."""
    if not importing:
        library, source = copy.deepcopy(library), copy.deepcopy(source)
    records, names, locations = {}, {}, {}
    references = {}

    def voice(value):
        _check(isinstance(value, dict) and value.get('mode') in ('preset','clone'),
               f'{location} 配音设置无效')
        _check(not (set(value) - {'mode','speaker','reference','referenceText','style'}),
               f'{location} 配音设置包含未知字段')
        if value['mode'] == 'preset':
            _check(value.get('speaker') in SPEAKERS, f'{location} 预设音色无效')
        if 'style' in value:
            _check(isinstance(value['style'], str) and len(value['style']) <= 300,
                   f'{location} 语气说明无效')
        if 'referenceText' in value:
            _check(isinstance(value['referenceText'], str) and len(value['referenceText']) <= 500,
                   f'{location} 参考文本无效')
        reference = value.get('reference')
        if value['mode'] == 'clone' or reference is not None:
            _check(isinstance(reference, str) and KEY.fullmatch(reference),
                   f'{location} 参考音频编号无效')
            entry = references.setdefault(reference, dict(
                id=uuid4().hex if importing else reference, location=location))
            if importing:
                value['reference'] = entry['id']

    def visit(key, kind):
        _check(isinstance(key, str) and KEY.fullmatch(key))
        item = source.get(key)
        _check(item and item['status'] == 'success' and item['kind'] == kind,
               f'{location} 缺少可用素材 {_media(key, kind)}')
        if key in names:
            _check(key in records, '素材引用出现循环')
            return names[key]
        req = item['request'].copy()
        (validate_video if kind == 'video' else validate)(req)
        _check(item['id'] == req['id'] == key and req['kind'] == kind and type(item['seed']) is int)
        names[key] = req['id'] = uuid4().hex if importing else key
        req.pop('retryOf', None)
        for field, target in (('board','board'), ('reference','character'), ('visual','board')):
            if field in req:
                req[field] = visit(req[field], target)
        records[key] = dict(id=req['id'], kind=kind, request=req, seed=item['seed'], status='success',
                            sha256=item.get('sha256'))
        locations[key] = location
        return names[key]

    def image(job, kind):
        _check(job['kind'] == kind)
        if 'visual' in job:
            if job['status'] != 'success' and source.get(job['visual'],{}).get('status') != 'success':
                job.pop('visual')
            else:
                job['visual'] = visit(job['visual'], 'board')
        if job['status'] in ('failed','cancelled'):
            _check(isinstance(job['id'], str) and KEY.fullmatch(job['id']))
            if importing:
                job['id'] = uuid4().hex
            job['rejected'] = True
            if 'previous' in job:
                image(job['previous'], kind)
            return
        _check(job['status'] == 'success', '请等待队列完成或取消后再备份')
        job['id'] = visit(job['id'], kind)
        job.pop('previous', None)

    def cut_versions(cut):
        _check(isinstance(cut.get('motion',''), str) and isinstance(cut.get('takes',[]), list)
               and type(cut.get('offset',0)) in (int, float) and 0 <= cut.get('offset',0) <= 5
               and cut.get('tail','hold') in ('hold','loop') and type(cut.get('nextVersion',1)) is int)
        if 'job' in cut:
            _check(cut['job']['status'] in ('failed','cancelled'), '请等待动态任务完成或取消后再备份')
            cut.pop('job')
        if 'motionSource' in cut:
            cut['motionSource'] = visit(cut['motionSource'], 'board')
        ids = set()
        for take in cut.get('takes', []):
            _check(type(take['version']) is int and take['version'] > 0 and take['id'] not in ids)
            key = take['id']
            take['id'] = visit(key, 'video')
            req = source[key]['request']
            _check(all(take.get(f) == req.get(f) for f in ('board','motion','model','profile'))
                   and take.get('seed', source[key]['seed']) == source[key]['seed'],
                   f'{location} 视频版本和素材来源不符 {key}')
            take['board'] = names[req['board']]
            ids.add(key)
        if 'selected' in cut:
            _check(cut['selected'] in ids, f'{location} 采用版不在镜头中')
            cut['selected'] = names[cut['selected']]

    projects = library['list']
    _check(isinstance(projects, list) and type(library['current']) is int and 0 <= library['current'] < len(projects))
    for project in projects:
        _check(all(isinstance(project[k], str) for k in ('title','idea','role','look')))
        shots = project['shots']
        _check(isinstance(shots, list) and type(project['index']) is int
               and 0 <= project['index'] < max(1,len(shots)) and (shots or project['step'] in (0,1))
               and all(type(project[k]) is int and project[k] in range(n)
                       for k,n in [('type',2),('engine',3),('ratio',3),('step',7)])
               and project.get('model','h3') in ('wan','h3') and project.get('profile','draft') == 'draft')
        location = project['title'][:40]
        if 'voice' in project:
            voice(project['voice'])
        for field in ('character','otherCharacter'):
            if field in project:
                image(project[field], 'character')
        for i, shot in enumerate(project['shots'], 1):
            location = f"{project['title'][:40]} 第 {i} 镜"
            _check(all(isinstance(shot[k],str) for k in ('title','prompt','caption','scale','move'))
                   and type(shot['img']) is int and type(shot['seconds']) is int and 2 <= shot['seconds'] <= 10
                   and 'until' not in shot and shot['status'] in ('草稿','已完成'), f'{location} 分镜数据无效或仍在排队')
            if 'cue' in shot:
                cue = shot['cue']
                _check(cue['presence'] in ('actor','back','hands','none')
                       and all(isinstance(cue[k],str) for k in ('scene','prop')))
            if 'voice' in shot:
                voice(shot['voice'])
            for field in ('job','otherJob'):
                if field in shot:
                    image(shot[field], 'board')
            for field in ('cut','otherCut'):
                if field in shot:
                    cut_versions(shot[field])
    return records, locations, references


def _media(key, kind):
    return key + ('/result.mp4' if kind == 'video' else '/result.png')


def backup(jobs, library, stream):
    with jobs.lock:
        records, locations, references = _references(library, jobs.jobs)
    with ZipFile(stream, 'w') as archive:
        for key, job in records.items():
            name = _media(key, job['kind'])
            path = jobs.root / name
            _check(path.is_file() and path.resolve() == path, f'{locations[key]} 找不到素材 {name}')
            _check(stream.tell() + path.stat().st_size <= MAX_ARCHIVE, '备份超过 1 GiB')
            info = ZipInfo.from_file(path, name)
            info.compress_type = ZIP_STORED
            digest = hashlib.sha256()
            with path.open('rb') as source, archive.open(info, 'w', force_zip64=True) as target:
                for chunk in iter(lambda: source.read(1024*1024), b''):
                    digest.update(chunk)
                    target.write(chunk)
            _check(not job['sha256'] or job['sha256'] == digest.hexdigest(),
                   f'{locations[key]} 素材校验失败 {name}')
            job['sha256'] = digest.hexdigest()
        reference_manifest = {}
        for key, reference in references.items():
            name = f'tts/refs/{key}.wav'
            path = jobs.root / name
            _check(path.is_file() and path.resolve() == path,
                   f"{reference['location']} 找不到参考音频 {name}")
            _check(stream.tell() + path.stat().st_size <= MAX_ARCHIVE, '备份超过 1 GiB')
            try:
                seconds = audio_duration(path)
            except ValueError as exc:
                raise ValueError(f"{reference['location']} 参考音频无效 {name}") from exc
            info = ZipInfo.from_file(path, name)
            info.compress_type = ZIP_STORED
            digest = hashlib.sha256()
            with path.open('rb') as source, archive.open(info, 'w', force_zip64=True) as target:
                for chunk in iter(lambda: source.read(1024*1024), b''):
                    digest.update(chunk)
                    target.write(chunk)
            reference_manifest[key] = dict(sha256=digest.hexdigest(), seconds=round(seconds, 3))
        manifest = json.dumps(dict(format=1, library=library, jobs=records,
                                    references=reference_manifest),
                              ensure_ascii=False, allow_nan=False).encode()
        _check(len(manifest) <= MAX_JSON, '项目清单过大')
        archive.writestr('manifest.json', manifest)
    _check(stream.tell() <= MAX_ARCHIVE, '备份超过 1 GiB')


def restore(jobs, stream):
    with TemporaryDirectory(dir=jobs.root) as temp, ZipFile(stream) as archive:
        members = archive.infolist()
        files = set(archive.namelist())
        _check(len(files) == len(members)
               and all(m.compress_type == ZIP_STORED and m.file_size == m.compress_size
                       and not stat.S_ISLNK(m.external_attr >> 16) and not m.flag_bits & 1 for m in members)
               and sum(m.file_size for m in members) <= MAX_ARCHIVE
               and archive.getinfo('manifest.json').file_size <= MAX_JSON, '备份包格式或大小不符')
        manifest = json.loads(archive.read('manifest.json'))
        _check(manifest['format'] == 1)
        library, source = manifest['library'], manifest['jobs']
        records, locations, references = _references(library, source, importing=True)
        reference_manifest = manifest.get('references', {})
        _check(isinstance(reference_manifest, dict) and reference_manifest.keys() == references.keys()
               and all(isinstance(value, dict) and set(value) == {'sha256','seconds'}
                       and isinstance(value['sha256'], str) and len(value['sha256']) == 64
                       and all(c in '0123456789abcdef' for c in value['sha256'])
                       and type(value['seconds']) in (int, float) and 0.5 <= value['seconds'] <= 30
                       for value in reference_manifest.values()),
               '备份的参考音频清单无效')
        _check(records.keys() == source.keys(), '备份含多余任务或文件')
        expected = {'manifest.json'} | {_media(key, job['kind']) for key, job in records.items()}
        expected.update(f'tts/refs/{key}.wav' for key in references)
        for key, job in records.items():
            name = _media(key, job['kind'])
            path = Path(temp) / _media(job['id'], job['kind'])
            path.parent.mkdir()
            _check(name in files, f'{locations[key]} 缺少素材 {name}')
            with archive.open(name) as src, path.open('xb') as dst:
                shutil.copyfileobj(src, dst, 256*1024)
            _check(checksum(path) == job['sha256'], f'{locations[key]} 素材校验失败 {name}')
            save(path.parent/'job.json', job)
        for key, reference in references.items():
            name = f'tts/refs/{key}.wav'
            path = Path(temp) / 'tts' / 'refs' / f"{reference['id']}.wav"
            path.parent.mkdir(parents=True, exist_ok=True)
            _check(name in files, f"{reference['location']} 缺少参考音频 {name}")
            with archive.open(name) as src, path.open('xb') as dst:
                shutil.copyfileobj(src, dst, 256*1024)
            _check(checksum(path) == reference_manifest[key]['sha256'],
                   f"{reference['location']} 参考音频校验失败 {name}")
            try:
                seconds = audio_duration(path)
            except ValueError as exc:
                raise ValueError(f"{reference['location']} 参考音频无效 {name}") from exc
            _check(abs(seconds-reference_manifest[key]['seconds']) <= .01,
                   f"{reference['location']} 参考音频时长不符 {name}")
            save(path.with_suffix('.json'), dict(id=reference['id'], seconds=round(seconds, 3),
                                                 created=time.time()))
        _check(files == expected, '备份含多余任务或文件')
        with jobs.lock:
            for job in records.values():
                _check(job['id'] not in jobs.jobs and not (jobs.root / job['id']).exists())
            refs_root = jobs.root / 'tts' / 'refs'
            for reference in references.values():
                target = refs_root / f"{reference['id']}.wav"
                _check(not target.exists() and not target.with_suffix('.json').exists(),
                       '恢复项目与已有参考音频编号冲突')
            if references:
                refs_root.mkdir(parents=True, exist_ok=True)
            published = []
            published_refs = []
            try:
                for job in records.values():
                    key = job['id']
                    (Path(temp) / key).rename(jobs.root / key)
                    jobs.jobs[key] = job
                    published.append(key)
                for reference in references.values():
                    key = reference['id']
                    staged = Path(temp) / 'tts' / 'refs'
                    (staged / f'{key}.wav').rename(refs_root / f'{key}.wav')
                    published_refs.append(key)
                    (staged / f'{key}.json').rename(refs_root / f'{key}.json')
            except BaseException:
                for key in published:
                    jobs.jobs.pop(key, None)
                    shutil.rmtree(jobs.root / key, ignore_errors=True)
                for key in published_refs:
                    (refs_root / f'{key}.wav').unlink(missing_ok=True)
                    (refs_root / f'{key}.json').unlink(missing_ok=True)
                raise
        return library
