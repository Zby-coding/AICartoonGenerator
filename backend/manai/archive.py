"""Portable local projects. Only referenced successful media may enter the queue."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile, ZipInfo, ZIP_STORED

from .local_images import KEY, validate, validate_video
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
            for field in ('job','otherJob'):
                if field in shot:
                    image(shot[field], 'board')
            for field in ('cut','otherCut'):
                if field in shot:
                    cut_versions(shot[field])
    return records, locations


def _media(key, kind):
    return key + ('/result.mp4' if kind == 'video' else '/result.png')


def backup(jobs, library, stream):
    with jobs.lock:
        records, locations = _references(library, jobs.jobs)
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
        manifest = json.dumps(dict(format=1, library=library, jobs=records), ensure_ascii=False, allow_nan=False).encode()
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
        records, locations = _references(library, source, importing=True)
        _check(records.keys() == source.keys() and len(members) <= len(records)+1, '备份含多余任务或文件')
        for key, job in records.items():
            name = _media(key, job['kind'])
            path = Path(temp) / _media(job['id'], job['kind'])
            path.parent.mkdir()
            _check(name in files, f'{locations[key]} 缺少素材 {name}')
            with archive.open(name) as src, path.open('xb') as dst:
                shutil.copyfileobj(src, dst, 256*1024)
            _check(checksum(path) == job['sha256'], f'{locations[key]} 素材校验失败 {name}')
            save(path.parent/'job.json', job)
        with jobs.lock:
            for job in records.values():
                _check(job['id'] not in jobs.jobs and not (jobs.root / job['id']).exists())
            published = []
            try:
                for job in records.values():
                    key = job['id']
                    (Path(temp) / key).rename(jobs.root / key)
                    jobs.jobs[key] = job
                    published.append(key)
            except BaseException:
                for key in published:
                    jobs.jobs.pop(key, None)
                    shutil.rmtree(jobs.root / key, ignore_errors=True)
                raise
        return library
