import importlib.util
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ['BOT_TOKEN'] = 'test-token'
os.environ['ADMIN_ID'] = '1'
TMP = tempfile.TemporaryDirectory()
os.environ['DATA_DIR'] = TMP.name
os.environ['HOST_DATA_DIR'] = TMP.name
spec = importlib.util.spec_from_file_location('hosting', Path(__file__).parents[1] / 'main.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def person(uid):
    return SimpleNamespace(id=uid, username=f'user{uid}')


def callback(uid, action):
    message = SimpleNamespace(reply_text=AsyncMock(), reply_document=AsyncMock())
    query = SimpleNamespace(from_user=person(uid), data=action, answer=AsyncMock(), message=message)
    return SimpleNamespace(callback_query=query), message


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        m.db.execute('DELETE FROM files'); m.db.execute('DELETE FROM users'); m.db.commit()
        shutil.rmtree(m.DATA / 'users', ignore_errors=True)
        (m.DATA / 'users').mkdir()
        self.bot = SimpleNamespace(send_document=AsyncMock(), send_message=AsyncMock())
        self.ctx = SimpleNamespace(bot=self.bot)

    async def test_approval_and_admin_permissions(self):
        m.ensure_user(person(2))
        p = m.DATA / 'pending' / 'pending1'
        p.write_text('print("hi")')
        fid = m.db.execute("INSERT INTO files(user_id,filename,pending_path,status) VALUES (2,'main.py','pending1','pending')").lastrowid
        m.db.commit()
        u, msg = callback(2, f'approve:{fid}')
        await m.buttons(u, self.ctx)
        self.assertIn('Admin access only', msg.reply_text.call_args.args[0])
        self.assertEqual(m.db.execute('SELECT status FROM files WHERE id=?', (fid,)).fetchone()[0], 'pending')
        a, msg = callback(1, f'approve:{fid}')
        with patch.object(m, 'stop_container', return_value=False):
            await m.buttons(a, self.ctx)
        self.assertEqual(m.db.execute('SELECT status FROM files WHERE id=?', (fid,)).fetchone()[0], 'approved')
        self.assertEqual((m.DATA / 'users/2/main.py').read_text(), 'print("hi")')
        self.assertFalse(p.exists())
        self.bot.send_message.assert_awaited()

    async def test_ban_plan_and_launch(self):
        m.ensure_user(person(2))
        a, _ = callback(1, 'setplan:2:pro')
        await m.buttons(a, self.ctx)
        self.assertEqual(m.get_user(2)['plan'], 'pro')
        a, _ = callback(1, 'ban:2')
        with patch.object(m, 'stop_container', return_value=True):
            await m.buttons(a, self.ctx)
        self.assertEqual(m.get_user(2)['banned'], 1)
        u, msg = callback(2, 'run')
        await m.buttons(u, self.ctx)
        self.assertIn('banned', msg.reply_text.call_args.args[0])
        a, _ = callback(1, 'unban:2')
        await m.buttons(a, self.ctx)
        self.assertEqual(m.get_user(2)['banned'], 0)
        fid = m.db.execute("INSERT INTO files(user_id,filename,status) VALUES (2,'main.py','approved')").lastrowid
        m.db.commit()
        u, msg = callback(2, f'start:{fid}')
        with patch.object(m, 'run_container') as runner:
            await m.buttons(u, self.ctx)
            runner.assert_called_once_with(2, 'main.py')

    async def test_upload_stays_pending_and_sends_admin(self):
        class File:
            async def download_to_drive(self, custom_path):
                Path(custom_path).write_text('print(1)')
        doc = SimpleNamespace(file_name='main.py', file_size=8, file_id='abc', get_file=AsyncMock(return_value=File()))
        message = SimpleNamespace(document=doc, reply_text=AsyncMock())
        update = SimpleNamespace(effective_user=person(2), message=message)
        await m.upload(update, self.ctx)
        self.assertEqual(m.db.execute('SELECT status FROM files').fetchone()[0], 'pending')
        self.bot.send_document.assert_awaited_once()
        self.assertFalse((m.DATA / 'users/2/main.py').exists())

    def test_names(self):
        for name in ['../main.py', '/main.py', '.env', 'x.sh', 'a b.py', 'bad.TXT']:
            self.assertIsNone(m.safe_filename(name))
        self.assertEqual(m.safe_filename('requirements.txt'), 'requirements.txt')
        self.assertEqual(m.safe_filename('main.py'), 'main.py')

    def test_application_builds(self):
        from telegram.ext import Application, CommandHandler, filters
        app = Application.builder().token('123456:fake').build()
        app.add_handler(CommandHandler('start', m.home, filters=filters.ChatType.PRIVATE))

if __name__ == '__main__':
    unittest.main()
