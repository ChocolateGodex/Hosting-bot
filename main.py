"""Telegram Bot Hosting: approval-first, single-host Python bot runner."""
import asyncio
import logging
import os
import re
import shutil
import sqlite3
from pathlib import Path
from uuid import uuid4

import docker
from docker.errors import APIError, DockerException, ImageNotFound, NotFound
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
log = logging.getLogger('hosting')
TOKEN = os.environ.get('BOT_TOKEN', '')
try:
    ADMIN_ID = int(os.environ.get('ADMIN_ID', '0'))
except ValueError:
    raise SystemExit('ADMIN_ID must be a numeric Telegram user ID')
if not TOKEN or not ADMIN_ID:
    raise SystemExit('Set BOT_TOKEN and ADMIN_ID in the environment')
DATA = Path(os.environ.get('DATA_DIR', '/data')).resolve()
HOST_DATA = Path(os.environ.get('HOST_DATA_DIR', str(DATA)))
if not HOST_DATA.is_absolute():
    raise SystemExit('HOST_DATA_DIR must be an absolute path on the Docker host')
IMAGE = os.environ.get('RUNNER_IMAGE', 'python:3.12-slim')
MAX_BYTES = 2 * 1024 * 1024
PLANS = {'free': 3, 'pro': 10, 'max': 25}
DATA.mkdir(parents=True, exist_ok=True)
(DATA / 'pending').mkdir(exist_ok=True)
(DATA / 'users').mkdir(exist_ok=True)
db = sqlite3.connect(DATA / 'hosting.sqlite3')
db.row_factory = sqlite3.Row
db.executescript('''
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT NOT NULL DEFAULT '',
  plan TEXT NOT NULL DEFAULT 'free', banned INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
  filename TEXT NOT NULL, pending_path TEXT, status TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS files_user_status ON files(user_id, status);
''')
db.commit()


def keyboard(rows):
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=data) for label, data in row] for row in rows])


def ensure_user(user):
    db.execute('INSERT INTO users(id, username) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET username=excluded.username',
               (user.id, user.username or ''))
    db.commit()
    return db.execute('SELECT * FROM users WHERE id=?', (user.id,)).fetchone()


def get_user(uid):
    return db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()


def safe_filename(name):
    # Flat names only: no paths, Unicode ambiguity, dotfiles, or shell characters.
    if not name or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\.(?:py|txt)', name):
        return None
    return name


def menu(uid):
    rows = [[('📁 My files', 'files'), ('🚀 Run a bot', 'run')],
            [('⏹ Stop bot', 'stop'), ('📋 Logs', 'logs')],
            [('💎 My plan', 'plan'), ('ℹ️ Help', 'help')]]
    if uid == ADMIN_ID:
        rows.append([('🛡 Admin panel', 'admin')])
    return keyboard(rows)


def home_row():
    return [('🏠 Home', 'home')]


async def home(update, context):
    user = ensure_user(update.effective_user)
    if user['banned'] and user['id'] != ADMIN_ID:
        await update.effective_message.reply_text('Your account is banned. Contact the administrator.')
        return
    await update.effective_message.reply_text(
        '🤖 Telegram Bot Hosting\n\nUpload Python files and .txt dependency lists here. '
        'Each file needs admin approval before it can be used. Choose an action below.',
        reply_markup=menu(user['id']))


def client():
    return docker.from_env(timeout=20)


def container_name(uid):
    return f'tbh-user-{uid}'


def stop_container(uid):
    c = client()
    try:
        try:
            container = c.containers.get(container_name(uid))
            container.remove(force=True)
            return True
        except NotFound:
            return False
    finally:
        c.close()


def run_container(uid, filename):
    c = client()
    try:
        try:
            existing = c.containers.get(container_name(uid))
            existing.reload()
            if existing.status == 'running':
                raise ValueError('A bot is already running. Stop it first.')
            existing.remove(force=True)
        except NotFound:
            pass
        try:
            c.images.get(IMAGE)
        except ImageNotFound:
            c.images.pull(IMAGE)
        # The filename is passed as an argument, never interpolated into shell code.
        script = '''set -eu
mkdir -p /tmp/deps
for f in /workspace/*.txt; do
  [ -f "$f" ] || continue
  python -m pip install --disable-pip-version-check --no-cache-dir --target /tmp/deps -r "$f"
done
export PYTHONPATH="/tmp/deps:/workspace"
exec python -u "/workspace/$1"
'''
        c.containers.run(
            IMAGE, ['sh', '-c', script, 'runner', filename], detach=True,
            name=container_name(uid), user='65534:65534', working_dir='/workspace',
            volumes={str(HOST_DATA / 'users' / str(uid)): {'bind': '/workspace', 'mode': 'ro'}},
            read_only=True, tmpfs={'/tmp': 'rw,nosuid,nodev,size=256m'},
            mem_limit='256m', nano_cpus=500_000_000, pids_limit=128,
            cap_drop=['ALL'], security_opt=['no-new-privileges:true'],
            environment={'PYTHONDONTWRITEBYTECODE': '1', 'HOME': '/tmp'},
            labels={'app': 'telegram-bot-hosting', 'owner': str(uid)},
            restart_policy={'Name': 'no'},
            log_config={'type': 'json-file', 'config': {'max-size': '5m', 'max-file': '2'}},
        )
    finally:
        c.close()


def read_logs(uid):
    c = client()
    try:
        cont = c.containers.get(container_name(uid))
        cont.reload()
        output = cont.logs(tail=80).decode('utf-8', errors='replace')[-3500:]
        return f'Status: {cont.status}\n\n{output or "(No output yet.)"}'
    except NotFound:
        return 'No bot container found.'
    finally:
        c.close()


async def upload(update, context):
    user = ensure_user(update.effective_user)
    if user['banned']:
        await update.message.reply_text('Your account is banned. Contact the administrator.')
        return
    doc = update.message.document
    name = safe_filename(doc.file_name)
    if not name:
        await update.message.reply_text('Use a simple filename ending in .py or .txt (letters, numbers, dots, hyphens and underscores).')
        return
    if not doc.file_size or doc.file_size > MAX_BYTES:
        await update.message.reply_text('File must be non-empty and no larger than 2 MB.')
        return
    count = db.execute("SELECT COUNT(*) FROM files WHERE user_id=? AND status IN ('pending','approved')", (user['id'],)).fetchone()[0]
    # Replacements count too until the admin reviews them.
    if count >= PLANS.get(user['plan'], PLANS['free']):
        await update.message.reply_text('Your plan file limit is reached. Delete a file or ask the admin for an upgrade.')
        return
    pending = DATA / 'pending' / uuid4().hex
    try:
        tgfile = await doc.get_file()
        await tgfile.download_to_drive(custom_path=pending)
        if pending.stat().st_size > MAX_BYTES:
            pending.unlink(missing_ok=True)
            await update.message.reply_text('File exceeds 2 MB.')
            return
        cur = db.execute("INSERT INTO files(user_id,filename,pending_path,status) VALUES(?,?,?,'pending')", (user['id'], name, pending.name))
        db.commit()
        fid = cur.lastrowid
        # Send Telegram's copy, not an executable document from the host filesystem.
        await context.bot.send_document(chat_id=ADMIN_ID, document=doc.file_id,
            caption=f'Approval #{fid}\nUser: {user["id"]} (@{user["username"] or "no_username"})\nFile: {name}',
            reply_markup=keyboard([[('✅ Approve', f'approve:{fid}'), ('❌ Reject', f'reject:{fid}')]]))
        await update.message.reply_text('📨 Sent to the admin for approval. It cannot run until approved.', reply_markup=menu(user['id']))
    except Exception:
        log.exception('Upload or admin notification failed')
        # Keep a recorded pending request when notification fails; admin can review it in-panel.
        if not db.execute('SELECT 1 FROM files WHERE pending_path=?', (pending.name,)).fetchone():
            pending.unlink(missing_ok=True)
        await update.message.reply_text('Could not complete the upload notification. Ask the admin to check Pending approvals.')


async def notify(context, uid, text):
    try:
        await context.bot.send_message(chat_id=uid, text=text)
    except Exception:
        log.info('Could not notify user %s', uid)


async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user = ensure_user(q.from_user)
    uid, action = user['id'], q.data or ''
    if user['banned'] and uid != ADMIN_ID:
        await q.message.reply_text('Your account is banned. Contact the administrator.')
        return
    admin_action = action == 'admin' or action.startswith(('pending:', 'approve:', 'reject:', 'users:', 'user:', 'ban:', 'unban:', 'plans:', 'setplan:', 'adminfiles:', 'adminstop:', 'admindel:', 'view:'))
    if admin_action and uid != ADMIN_ID:
        await q.message.reply_text('Admin access only.')
        return
    try:
        if action == 'home':
            await q.message.reply_text('🤖 Telegram Bot Hosting', reply_markup=menu(uid))
        elif action == 'help':
            await q.message.reply_text('Send .py and .txt files as documents. Every file is reviewed by the admin. After approval, tap Run a bot and choose a Python entry point. Every approved .txt file is installed with pip -r when starting. Only one bot can run at a time. Stop and start again to apply changes.', reply_markup=keyboard([home_row()]))
        elif action == 'plan':
            await q.message.reply_text(f'💎 Plan: {user["plan"].upper()}\nFile slots: {PLANS.get(user["plan"], 3)}\nFile size: up to 2 MB each\nRunning bots: 1\n\nAsk the admin to change your plan.', reply_markup=keyboard([home_row()]))
        elif action in ('files', 'run'):
            files = db.execute("SELECT * FROM files WHERE user_id=? AND status='approved' ORDER BY id DESC", (uid,)).fetchall()
            if action == 'run':
                files = [f for f in files if f['filename'].lower().endswith('.py')]
                rows = [[(f['filename'], f'start:{f["id"]}')] for f in files]
                title = '🚀 Select an approved Python entry point:'
            else:
                rows = [[('🗑 ' + f['filename'], f'delete:{f["id"]}')] for f in files]
                pending_count = db.execute("SELECT COUNT(*) FROM files WHERE user_id=? AND status='pending'", (uid,)).fetchone()[0]
                title = f'📁 Approved files (tap to delete). Pending: {pending_count}'
            await q.message.reply_text(title + ('' if rows else '\nNothing here yet.'), reply_markup=keyboard(rows + [home_row()]))
        elif action.startswith('start:'):
            fid = int(action.split(':')[1])
            f = db.execute("SELECT * FROM files WHERE id=? AND user_id=? AND status='approved'", (fid, uid)).fetchone()
            if not f or not f['filename'].lower().endswith('.py'):
                raise ValueError('That approved Python file was not found.')
            await q.message.reply_text('Starting your container. Dependencies install on every start; check Logs for progress.')
            await asyncio.to_thread(run_container, uid, f['filename'])
            await q.message.reply_text('✅ Container started. Tap Logs to check whether your bot is running.', reply_markup=menu(uid))
        elif action == 'stop':
            stopped = await asyncio.to_thread(stop_container, uid)
            await q.message.reply_text('⏹ Container stopped and removed.' if stopped else 'No container found.', reply_markup=menu(uid))
        elif action == 'logs':
            result = await asyncio.to_thread(read_logs, uid)
            await q.message.reply_text(result, reply_markup=keyboard([home_row()]))
        elif action.startswith('delete:'):
            fid = int(action.split(':')[1])
            f = db.execute("SELECT * FROM files WHERE id=? AND user_id=? AND status='approved'", (fid, uid)).fetchone()
            if not f:
                raise ValueError('File not found.')
            await asyncio.to_thread(stop_container, uid)
            (DATA / 'users' / str(uid) / f['filename']).unlink(missing_ok=True)
            db.execute("UPDATE files SET status='deleted' WHERE id=?", (fid,)); db.commit()
            await q.message.reply_text('Deleted. Your container was stopped to keep its files consistent.', reply_markup=menu(uid))
        elif action == 'admin':
            await q.message.reply_text('🛡 Admin panel', reply_markup=keyboard([[('📨 Pending approvals', 'pending:0')], [('👥 Users', 'users:0')], home_row()]))
        elif action.startswith('pending:'):
            offset = max(0, int(action.split(':')[1]))
            files = db.execute("SELECT * FROM files WHERE status='pending' ORDER BY id LIMIT 10 OFFSET ?", (offset,)).fetchall()
            rows = [[(f'#{f["id"]} • {f["user_id"]} • {f["filename"][:20]}', f'view:{f["id"]}')] for f in files]
            nav = []
            if offset: nav.append(('⬅️ Previous', f'pending:{max(0, offset-10)}'))
            if len(files) == 10: nav.append(('Next ➡️', f'pending:{offset+10}'))
            if nav: rows.append(nav)
            rows.append([('🛡 Admin', 'admin')])
            await q.message.reply_text('📨 Pending approvals' + ('' if files else '\nNone on this page.'), reply_markup=keyboard(rows))
        elif action.startswith('view:'):
            f = db.execute("SELECT * FROM files WHERE id=? AND status='pending'", (int(action.split(':')[1]),)).fetchone()
            if not f: raise ValueError('This request is no longer pending.')
            with (DATA / 'pending' / f['pending_path']).open('rb') as stream:
                await q.message.reply_document(stream, filename=f['filename'], caption=f'Approval #{f["id"]}\nUser: {f["user_id"]}\nFile: {f["filename"]}', reply_markup=keyboard([[('✅ Approve', f'approve:{f["id"]}'), ('❌ Reject', f'reject:{f["id"]}')], [('⬅️ Pending', 'pending:0')]]))
        elif action.startswith(('approve:', 'reject:')):
            verb, number = action.split(':'); fid = int(number)
            f = db.execute("SELECT * FROM files WHERE id=? AND status='pending'", (fid,)).fetchone()
            if not f: raise ValueError('This request is no longer pending.')
            path = DATA / 'pending' / f['pending_path']
            if verb == 'approve':
                target_user = get_user(f['user_id'])
                if not target_user or target_user['banned']:
                    raise ValueError('Cannot approve files for a banned user.')
                await asyncio.to_thread(stop_container, f['user_id'])
                folder = DATA / 'users' / str(f['user_id'])
                folder.mkdir(parents=True, exist_ok=True, mode=0o755)
                # Container runs as nobody; never mark uploaded files executable.
                shutil.copyfile(path, folder / f['filename'])
                (folder / f['filename']).chmod(0o644)
                db.execute("UPDATE files SET status='replaced' WHERE user_id=? AND filename=? AND status='approved'", (f['user_id'], f['filename']))
                db.execute("UPDATE files SET status='approved',pending_path=NULL WHERE id=?", (fid,))
            else:
                db.execute("UPDATE files SET status='rejected',pending_path=NULL WHERE id=?", (fid,))
            db.commit(); path.unlink(missing_ok=True)
            await q.message.reply_text(f'{"✅ Approved" if verb == "approve" else "❌ Rejected"}: {f["filename"]}', reply_markup=keyboard([[('📨 Pending', 'pending:0')], [('🛡 Admin', 'admin')]]))
            await notify(context, f['user_id'], f'Admin {"approved" if verb == "approve" else "rejected"} {f["filename"]}.' + (' Your container was stopped; start it again to use the updated files.' if verb == 'approve' else ''))
        elif action.startswith('users:'):
            offset = max(0, int(action.split(':')[1]))
            users = db.execute('SELECT * FROM users ORDER BY id LIMIT 10 OFFSET ?', (offset,)).fetchall()
            rows = [[(f'{"🚫 " if u["banned"] else ""}{u["id"]} • {u["plan"]}', f'user:{u["id"]}')] for u in users]
            nav = []
            if offset: nav.append(('⬅️ Previous', f'users:{max(0,offset-10)}'))
            if len(users) == 10: nav.append(('Next ➡️', f'users:{offset+10}'))
            if nav: rows.append(nav)
            rows.append([('🛡 Admin', 'admin')])
            await q.message.reply_text('👥 Users', reply_markup=keyboard(rows))
        elif action.startswith('user:'):
            target = get_user(int(action.split(':')[1]))
            if not target: raise ValueError('User not found.')
            tid = target['id']
            rows = [[('💎 Change plan', f'plans:{tid}'), ('📁 Manage files', f'adminfiles:{tid}')], [('⏹ Stop bot', f'adminstop:{tid}')]]
            if tid != ADMIN_ID: rows.append([('✅ Unban' if target['banned'] else '🚫 Ban', f'{"unban" if target["banned"] else "ban"}:{tid}')])
            rows.append([('⬅️ Users', 'users:0')])
            await q.message.reply_text(f'User: {tid}\nUsername: @{target["username"] or "none"}\nPlan: {target["plan"]}\nBanned: {"yes" if target["banned"] else "no"}', reply_markup=keyboard(rows))
        elif action.startswith(('ban:', 'unban:')):
            verb, num = action.split(':'); tid = int(num)
            if tid == ADMIN_ID or not get_user(tid): raise ValueError('Cannot change this account.')
            if verb == 'ban': await asyncio.to_thread(stop_container, tid)
            db.execute('UPDATE users SET banned=? WHERE id=?', (int(verb == 'ban'), tid)); db.commit()
            await notify(context, tid, 'Your account has been ' + ('banned.' if verb == 'ban' else 'unbanned.'))
            await q.message.reply_text('Account updated.', reply_markup=keyboard([[('⬅️ User', f'user:{tid}')]]))
        elif action.startswith('plans:'):
            tid = int(action.split(':')[1])
            if not get_user(tid): raise ValueError('User not found.')
            await q.message.reply_text('Choose a plan:', reply_markup=keyboard([[(f'{p.upper()} • {n} files', f'setplan:{tid}:{p}')] for p, n in PLANS.items()] + [[('⬅️ User', f'user:{tid}')]]))
        elif action.startswith('setplan:'):
            _, num, plan = action.split(':'); tid = int(num)
            if plan not in PLANS or not get_user(tid): raise ValueError('Invalid user or plan.')
            db.execute('UPDATE users SET plan=? WHERE id=?', (plan, tid)); db.commit()
            await notify(context, tid, f'Your plan is now {plan.upper()}.')
            await q.message.reply_text(f'Plan set to {plan.upper()}. Existing files are kept if over the new limit.', reply_markup=keyboard([[('⬅️ User', f'user:{tid}')]]))
        elif action.startswith('adminfiles:'):
            tid = int(action.split(':')[1])
            files = db.execute("SELECT * FROM files WHERE user_id=? AND status IN ('approved','pending') ORDER BY id DESC", (tid,)).fetchall()
            rows = [[(f'🗑 {f["filename"][:30]} ({f["status"]})', f'admindel:{f["id"]}')] for f in files]
            await q.message.reply_text('Tap a file to delete it.' if files else 'No active or pending files.', reply_markup=keyboard(rows + [[('⬅️ User', f'user:{tid}')]]))
        elif action.startswith('admindel:'):
            f = db.execute("SELECT * FROM files WHERE id=? AND status IN ('approved','pending')", (int(action.split(':')[1]),)).fetchone()
            if not f: raise ValueError('File not found.')
            if f['status'] == 'approved':
                await asyncio.to_thread(stop_container, f['user_id'])
                (DATA / 'users' / str(f['user_id']) / f['filename']).unlink(missing_ok=True)
            elif f['pending_path']:
                (DATA / 'pending' / f['pending_path']).unlink(missing_ok=True)
            db.execute("UPDATE files SET status='deleted',pending_path=NULL WHERE id=?", (f['id'],)); db.commit()
            await notify(context, f['user_id'], f'Admin deleted {f["filename"]}.')
            await q.message.reply_text('File deleted.', reply_markup=keyboard([[('⬅️ Files', f'adminfiles:{f["user_id"]}')]]))
        elif action.startswith('adminstop:'):
            tid = int(action.split(':')[1])
            if not get_user(tid): raise ValueError('User not found.')
            result = await asyncio.to_thread(stop_container, tid)
            await q.message.reply_text('Container stopped.' if result else 'No container found.', reply_markup=keyboard([[('⬅️ User', f'user:{tid}')]]))
        else:
            await q.message.reply_text('Unknown action. Open /start.')
    except (ValueError, FileNotFoundError) as exc:
        await q.message.reply_text(str(exc), reply_markup=keyboard([home_row()]))
    except (DockerException, APIError):
        log.exception('Docker operation failed')
        await q.message.reply_text('Docker could not complete that action. Ask the admin to check the service logs and Docker setup.', reply_markup=keyboard([home_row()]))
    except Exception:
        log.exception('Button action failed')
        await q.message.reply_text('Something went wrong. Ask the admin to check service logs.', reply_markup=keyboard([home_row()]))


async def private_only(update, context):
    if update.effective_message:
        await update.effective_message.reply_text('Please use this bot in a private chat.')


def main():
    app = Application.builder().token(TOKEN).concurrent_updates(False).build()
    app.add_handler(CommandHandler('start', home, filters=filters.ChatType.PRIVATE))
    app.add_handler(MessageHandler(filters.Document.ALL & filters.ChatType.PRIVATE, upload))
    app.add_handler(CallbackQueryHandler(buttons, pattern=r'.*'))
    app.add_handler(MessageHandler(~filters.ChatType.PRIVATE & filters.ALL, private_only))
    log.info('Starting Telegram Bot Hosting')
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)


if __name__ == '__main__':
    main()
