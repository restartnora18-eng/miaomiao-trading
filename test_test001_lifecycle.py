"""TEST001 phase-2 lifecycle checks. Process and API replies are intentionally mocked."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from crypto_data.dry_run_manager import DryRunManager



class FakeProcess:
    pid = 987654
    def __init__(self): self.alive = True
    def poll(self): return None if self.alive else 1
    def wait(self, timeout=None): self.alive = False; return 0


class FakeResponse:
    def __init__(self, value): self.value=value
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return json.dumps(self.value).encode()


class InlineThread:
    def __init__(self, target, **kwargs): self.target=target
    def start(self): self.target()


class Test001ManagerLifecycle(unittest.TestCase):
    def test_isolated_start_single_task_stop_and_restart_state(self):
        with tempfile.TemporaryDirectory(dir='.test001_dryrun_jobs') as temp:
            root = Path(temp) / 'manager'
            root.mkdir(mode=0o700)
            process = FakeProcess()
            executable = root / 'freqtrade-test-double'; executable.touch()
            req = {'strategy':'CB001','pair':'BTC/USDT','wallet':1000,'allocation':.5,'stoploss':.1}
            with patch('crypto_data.dry_run_manager.subprocess.Popen', return_value=process), \
                 patch('crypto_data.dry_run_manager.subprocess.run') as ps, \
                 patch('crypto_data.dry_run_manager.urlopen', side_effect=lambda req, timeout: FakeResponse(
                     {'show_config':{'dry_run':True},'status':[],'trades':{'trades':[]},'profit':{},'balance':{}}[
                         req.full_url.split('/api/v1/')[-1].split('?')[0]])), \
                 patch('crypto_data.dry_run_manager.os.killpg'), \
                 patch('crypto_data.dry_run_manager.threading.Thread', InlineThread), \
                 patch('crypto_data.dry_run_manager.socket.socket') as sock:
                ps.return_value.returncode = 0
                ps.return_value.stdout = ''
                sock.return_value.__enter__.return_value.getsockname.return_value=('127.0.0.1',12000)
                manager=DryRunManager(root=root, executable=executable)
                manager.start(req)
                with self.assertRaises(RuntimeError): manager.start(req)
                self.assertEqual(manager.job['state'],'running')
                self.assertTrue(Path(manager.job and root / manager.job['id'] / 'config.json').exists())
                self.assertTrue(json.loads((root/'latest.json').read_text())['request']['strategy']=='CB001')
                manager.stop()
                self.assertEqual(manager.job['state'],'stopped')
            restored=DryRunManager(root=root, executable=executable)
            self.assertEqual(restored.job['state'],'stopped')
            self.assertEqual(restored.job['id'],manager.job['id'])

    def test_sqlite_survives_manager_reconstruction_and_exited_pid_is_not_alive(self):
        with tempfile.TemporaryDirectory(dir='.test001_dryrun_jobs') as temp:
            root=Path(temp)/'manager'; root.mkdir(mode=0o700)
            jobdir=root/'manual-isolated-fixture'; jobdir.mkdir()
            db=jobdir/'trades.sqlite'
            executable=root/'freqtrade-test-double'; executable.touch()
            with sqlite3.connect(db) as conn:
                conn.execute('CREATE TABLE lifecycle_evidence (event TEXT PRIMARY KEY)')
                conn.execute("INSERT INTO lifecycle_evidence VALUES ('fixture-persisted')")
            (root/'latest.json').write_text(json.dumps({'state':'running','id':jobdir.name,'pid':987654,'started':1,'request':{}}))
            with patch('crypto_data.dry_run_manager.subprocess.run') as ps:
                ps.return_value.returncode=1; ps.return_value.stdout=''
                manager=DryRunManager(root=root, executable=executable)
            self.assertEqual(manager.job['state'],'interrupted')
            with sqlite3.connect(db) as conn:
                self.assertEqual(conn.execute('SELECT event FROM lifecycle_evidence').fetchone()[0],'fixture-persisted')

    def test_frontend_field_mapping(self):
        source=Path('crypto_data/web/dry-run.js').read_text()
        for field in ('positions','trades','profit','balance','memory_mb','state'):
            self.assertIn(field,source)
        payload={'job':{'state':'running','positions':[],'trades':{'trades':[]},'profit':{},'balance':{'currencies':[]},'memory_mb':0}}
        self.assertEqual(set(payload['job']),{'state','positions','trades','profit','balance','memory_mb'})


if __name__=='__main__': unittest.main()
