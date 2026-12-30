"""Use the workbench HTTP interface with a tiny, independent project library."""
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from zipfile import ZipFile

from backend.manai.archive import backup
from backend.manai.local_server import create_server
from backend.manai.media import convert
from backend.manai.pipeline import read, save
from backend.manai.metrics import checksum


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.board, self.clip = '1'*32, '2'*32
        image = dict(kind='board', id=self.board, ratio=0, style='film', character='主角',
                     prompt='灯塔', cue=dict(presence='none', scene='岸边', prop=''))
        video = dict(kind='video', id=self.clip, model='wan', board=self.board, motion='转向')
        for req in (image, video):
            path = self.root/req['id']
            path.mkdir()
            save(path/'job.json', dict(id=req['id'], kind=req['kind'], status='success',
                                       request=req, seed=6, created=1))
        convert('-f','lavfi','-i','color=size=64x64','-frames:v','1',str(self.root/self.board/'result.png'))
        self.movie = self.root/self.clip/'result.mp4'
        convert('-f','lavfi','-i','color=size=64x64:d=1','-c:v','libx264',str(self.movie))
        shot = dict(title='船', status='已完成', img=0, scale='近景', move='拉远', prompt='码头', caption='出发',
                    seconds=4, job=dict(kind='board',id=self.board,status='success'),
                    cut=dict(motion='转向',selected=self.clip,offset=.5,nextVersion=2,
                             takes=[dict(**video,version=1,seed=6)]))
        self.db = dict(current=0,list=[dict(engine=2,type=0,ratio=0,title='测试影片',role='主角',
                       idea='海边',look='黄衣',step=5,index=0,confirmed=True,locked=True,shots=[shot])])

    def request(self, root, path, data):
        with create_server(root, 0) as server:
            thread = Thread(target=server.serve_forever, args=(.02,), daemon=True)
            thread.start()
            try:
                http = HTTPConnection(*server.server_address,timeout=10)
                is_zip = isinstance(data, bytes)
                http.request('POST', path, data if is_zip else json.dumps(data).encode(),
                             {'Origin':server.origin,'Content-Type':'application/zip' if is_zip else 'application/json'})
                res = http.getresponse()
                return res.status, res.read()
            finally:
                server.shutdown()
                thread.join()

    def backup(self):
        status, data = self.request(self.root, '/api/library/backup', self.db)
        self.assertEqual(status, 200, data[:180])
        return data

    def test_restore_keeps_edits_and_independent_versions_without_overwriting(self):
        data = self.backup()
        target = self.root/'new'
        target.mkdir()
        (target/self.clip).mkdir()
        old = target/self.clip/'result.mp4'
        old.write_bytes(b'unrelated')
        status, body = self.request(target, '/api/library/restore', data)
        self.assertEqual(status, 200, body[:180])
        shot = json.loads(body)['list'][0]['shots'][0]
        take = shot['cut']['takes'][0]
        self.assertEqual(shot['cut']['selected'], take['id'])
        self.assertEqual(shot['cut']['offset'], .5)
        self.assertEqual(take['board'], shot['job']['id'])
        self.assertEqual((target/take['id']/'result.mp4').read_bytes(), self.movie.read_bytes())
        self.assertEqual(old.read_bytes(), b'unrelated')
        with create_server(target, 0) as server:
            self.assertEqual(server.jobs.get(take['id'])['status'],'success')

    def test_reference_audio_is_backed_up_and_remapped_on_restore(self):
        reference = '4'*32
        path = self.root/'tts'/'refs'/f'{reference}.wav'
        path.parent.mkdir(parents=True)
        convert('-f','lavfi','-i','sine=frequency=440:duration=1','-ar','24000','-ac','1',str(path))
        save(path.with_suffix('.json'), dict(id=reference, seconds=1.0, created=1))
        self.db['list'][0]['voice'] = dict(mode='clone', reference=reference, referenceText='你好')
        self.db['list'][0]['shots'][0]['voice'] = dict(
            mode='preset', speaker='Vivian', reference=reference)

        data = self.backup()
        with ZipFile(BytesIO(data)) as archive:
            self.assertIn(f'tts/refs/{reference}.wav', archive.namelist())
        target = self.root/'voice-restore'
        status, body = self.request(target, '/api/library/restore', data)
        self.assertEqual(status, 200, body[:180])
        restored = json.loads(body)['list'][0]
        new_reference = restored['voice']['reference']
        self.assertNotEqual(new_reference, reference)
        self.assertEqual(restored['shots'][0]['voice']['reference'], new_reference)
        self.assertEqual((target/'tts'/'refs'/f'{new_reference}.wav').read_bytes(), path.read_bytes())
        self.assertTrue((target/'tts'/'refs'/f'{new_reference}.json').is_file())

        path.unlink()
        status, body = self.request(self.root, '/api/library/backup', self.db)
        self.assertEqual(status, 400)
        self.assertIn('找不到参考音频', body.decode())

    def test_backup_does_not_rewrite_the_live_project_library(self):
        self.db['list'][0]['shots'][0]['cut']['job'] = dict(
            kind='video',id='3'*32,status='cancelled')
        before = json.loads(json.dumps(self.db))
        with create_server(self.root,0) as server:
            backup(server.jobs,self.db,BytesIO())
        self.assertEqual(self.db,before)

    def test_restore_rejects_corruption_without_publishing_partial_jobs(self):
        with ZipFile(BytesIO(self.backup())) as archive:
            files = {name:archive.read(name) for name in archive.namelist()}
        target = self.root/'restore'
        for mode in ('damaged','missing','extra','queued','bad-project','replaced'):
            with self.subTest(mode=mode):
                bundle = files.copy()
                manifest = json.loads(bundle['manifest.json'])
                name = self.clip+'/result.mp4'
                if mode == 'damaged': bundle[name] = b'incomplete'
                if mode == 'missing': del bundle[name]
                if mode == 'extra': bundle['../outside.txt'] = b'x'
                if mode == 'queued': manifest['jobs'][self.board]['status'] = 'queued'
                if mode == 'bad-project': manifest['library']['list'][0]['shots'][0]['seconds'] = 'bad'
                if mode == 'replaced': manifest['library']['list'][0]['shots'][0]['cut']['takes'][0]['motion'] = '走路'
                bundle['manifest.json'] = json.dumps(manifest).encode()
                data = BytesIO()
                with ZipFile(data, 'w') as archive:
                    for key, value in bundle.items(): archive.writestr(key, value)
                status, body = self.request(target, '/api/library/restore', data.getvalue())
                self.assertEqual(status, 400)
                if mode in ('damaged','missing'):
                    self.assertIn('第 1 镜', body.decode())
                    self.assertIn(name, body.decode())
                self.assertFalse(list(target.glob('*/job.json')))
                self.assertFalse((self.root/'outside.txt').exists())

    def test_missing_source_reports_which_shot_without_returning_an_incomplete_zip(self):
        self.movie.unlink()
        status, data = self.request(self.root, '/api/library/backup', self.db)
        self.assertEqual(status,400)
        self.assertIn('第 1 镜', data.decode())
        self.assertIn(self.clip+'/result.mp4', data.decode())

    def test_failed_retake_and_hidden_style_keep_their_last_good_media(self):
        shot = self.db['list'][0]['shots'][0]
        shot['caption'] = self.clip
        shot['otherJob'] = shot['job']
        shot['otherCut'] = dict(shot.pop('cut'),motionSource=self.board)
        shot['job'] = dict(kind='board',id='3'*32,status='failed',previous=shot['job'],visual=self.board)
        status, data = self.request(self.root/'copy','/api/library/restore',self.backup())
        self.assertEqual(status,200)
        copy = json.loads(data)['list'][0]['shots'][0]
        self.assertEqual(copy['caption'], self.clip)
        self.assertTrue(copy['job']['rejected'])
        board = copy['otherJob']['id']
        self.assertNotEqual(board,self.board)
        self.assertEqual(copy['job']['previous']['id'],board)
        self.assertNotEqual(copy['job']['id'],'3'*32)
        self.assertRegex(copy['job']['id'],'^[0-9a-f]{32}$')
        self.assertEqual(copy['otherCut']['motionSource'],board)
        self.assertEqual(copy['job']['visual'],board)
        self.assertEqual(copy['otherCut']['takes'][0]['board'],board)

    def test_only_intact_versions_with_verified_inputs_can_skip_inference(self):
        for path in [self.movie,self.root/self.board/'result.png']:
            job = path.parent/'job.json'
            save(job, dict(read(job),sha256=checksum(path)))
        take = dict(id=self.clip,board=self.board,model='wan',motion='转向',seed=6)
        def check(**changes):
            status, data = self.request(self.root,'/api/videos/available',dict(takes=[dict(take,**changes)]))
            self.assertEqual(status, 200)
            return json.loads(data)['available']
        self.assertEqual(check(), [self.clip])
        for changes in [dict(seed=7),dict(board='3'*32),dict(model='h3'),dict(profile='draft'),dict(motion='直行')]:
            self.assertEqual(check(**changes), [])
        original = self.movie.read_bytes()
        self.movie.write_bytes(original[:-20])
        self.assertEqual(check(), [])
        self.movie.write_bytes(original)
        (self.root/self.board/'result.png').write_bytes(b'corrupted')
        self.assertEqual(check(), [])
        self.assertEqual(len(list(self.root.glob('*/job.json'))), 2)

    def test_old_jobs_without_a_digest_are_verified_once_then_reused(self):
        for path in [self.movie,self.root/self.board/'result.png']:
            job = path.parent/'job.json'
            save(job, {k:v for k,v in read(job).items() if k != 'sha256'})
        take = dict(id=self.clip,board=self.board,model='wan',motion='转向',seed=6)
        def check():
            status, data = self.request(self.root,'/api/videos/available',dict(takes=[take]))
            self.assertEqual(status,200)
            return json.loads(data)['available']
        self.assertEqual(check(),[self.clip])
        self.assertEqual(check(),[self.clip])
        self.assertEqual(read(self.movie.parent/'job.json')['sha256'],checksum(self.movie))
        self.movie.write_bytes(self.movie.read_bytes()+b'changed')
        self.assertEqual(check(),[])
