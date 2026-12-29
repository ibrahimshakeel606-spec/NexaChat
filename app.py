import os
import time
import sqlite3
from datetime import datetime
from flask import Flask, render_template, request, jsonify
from flask_socketio import SocketIO, emit, join_room

app = Flask(__name__)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app.config['SECRET_KEY'] = 'pakconnect_master_2026'
app.config['UPLOAD_FOLDER'] = os.path.join(BASE_DIR, 'static', 'uploads')
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

socketio = SocketIO(app, cors_allowed_origins="*")

def norm_id(val):
    if not val:
        return ""
    s = str(val).strip().lower()
    if "@" in s or s == "pakai_bot":
        return s
    digits = "".join(ch for ch in s if ch.isdigit())
    if digits.startswith("92") and len(digits) == 12:
        return "+" + digits
    if digits.startswith("0") and len(digits) == 11:
        return "+92" + digits[1:]
    if len(digits) == 10 and digits.startswith("3"):
        return "+92" + digits
    return "+" + digits if digits else s

DB_NAME = os.path.join(BASE_DIR, "pakconnect.db")
online_users = set()

def init_db():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS users (phone TEXT PRIMARY KEY, name TEXT NOT NULL, pin TEXT DEFAULT '', dp_url TEXT DEFAULT '', bio TEXT DEFAULT 'Hey there! I am using NexaChat.')")
    c.execute("CREATE TABLE IF NOT EXISTS contacts (owner_phone TEXT, contact_phone TEXT, contact_name TEXT, is_blocked INTEGER DEFAULT 0, is_fav INTEGER DEFAULT 0, is_locked INTEGER DEFAULT 0, pinned_msg TEXT DEFAULT '', disappear_sec INTEGER DEFAULT 0, PRIMARY KEY (owner_phone, contact_phone))")
    c.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT, receiver TEXT, msg_type TEXT, content TEXT, file_name TEXT DEFAULT '', reply_to TEXT DEFAULT '', is_read INTEGER DEFAULT 0, is_deleted INTEGER DEFAULT 0, reaction TEXT DEFAULT '', expires_at INTEGER DEFAULT 0, timestamp TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS statuses (id INTEGER PRIMARY KEY AUTOINCREMENT, owner_phone TEXT, owner_name TEXT, text_content TEXT, media_url TEXT, created_at TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS channels (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, description TEXT, creator_phone TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS channel_posts (id INTEGER PRIMARY KEY AUTOINCREMENT, channel_id INTEGER, sender_name TEXT, content TEXT, timestamp TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS groups (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, creator_phone TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS group_members (group_id INTEGER, member_phone TEXT, PRIMARY KEY (group_id, member_phone))")
    c.execute("CREATE TABLE IF NOT EXISTS group_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER, sender_phone TEXT, sender_name TEXT, msg_type TEXT, content TEXT, file_name TEXT DEFAULT '', timestamp TEXT)")
    conn.commit()
    conn.close()

init_db()

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/manifest.json')
def manifest():
    return jsonify({
        "name": "NexaChat Messenger",
        "short_name": "NexaChat",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0f172a",
        "theme_color": "#2563eb",
        "icons": [{"src": "/static/icon.png?v=2", "sizes": "512x512", "type": "image/png"}]
    })

@app.route('/sw.js')
def service_worker():
    return app.response_class("self.addEventListener('fetch', function(event) {});", mimetype='application/javascript')

@app.route('/api/login', methods=['POST'])
def login():
    data = request.json
    phone = data.get('phone', '').strip()
    name = data.get('name', '').strip()
    pin = data.get('pin', '').strip()
    auto = data.get('auto', False)

    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT name, pin, dp_url, bio FROM users WHERE phone=?", (phone,))
    existing = c.fetchone()

    if existing:
        saved_name, saved_pin, dp_url, bio = existing
        if not auto and saved_pin and saved_pin != pin:
            conn.close()
            return jsonify({"status": "error", "message": "Incorrect Password / PIN!"})
        if name and not auto:
            c.execute("UPDATE users SET name=? WHERE phone=?", (name, phone))
            saved_name = name
    else:
        c.execute("INSERT INTO users (phone, name, pin) VALUES (?, ?, ?)", (phone, name, pin))
        saved_name, dp_url, bio = name, '', 'Hey there! I am using NexaChat.'

    conn.commit()
    c.execute("SELECT c.contact_phone, c.contact_name, COALESCE(c.is_blocked,0), u.dp_url, u.bio, COALESCE(c.is_fav,0), COALESCE(c.is_locked,0) FROM contacts c LEFT JOIN users u ON c.contact_phone = u.phone WHERE c.owner_phone=?", (phone,))
    contacts = []
    for row in c.fetchall():
        c_phone = row[0]
        c.execute("SELECT COUNT(*) FROM messages WHERE sender=? AND receiver=? AND is_read=0", (c_phone, phone))
        unread = c.fetchone()[0]
        contacts.append({"phone": c_phone, "name": row[1], "blocked": row[2], "dp": row[3] or "", "bio": row[4] or "Available", "online": c_phone in online_users, "unread": unread, "fav": row[5], "locked": row[6]})
    conn.close()
    return jsonify({"status": "success", "phone": phone, "name": saved_name, "dp": dp_url, "bio": bio, "contacts": contacts})

@app.route('/api/update_profile', methods=['POST'])
def update_profile():
    phone = request.form.get('phone')
    name = request.form.get('name')
    bio = request.form.get('bio')
    pin = request.form.get('pin', '')
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    if 'dp' in request.files and request.files['dp'].filename != '':
        dp = request.files['dp']
        fname = f"dp_{datetime.now().strftime('%Y%m%d%H%M%S%f')}_{dp.filename}"
        dp.save(os.path.join(app.config['UPLOAD_FOLDER'], fname))
        dp_url = f"/static/uploads/{fname}"
        c.execute("UPDATE users SET name=?, bio=?, pin=?, dp_url=? WHERE phone=?", (name, bio, pin, dp_url, phone))
    else:
        c.execute("UPDATE users SET name=?, bio=?, pin=? WHERE phone=?", (name, bio, pin, phone))
    c.execute("SELECT dp_url FROM users WHERE phone=?", (phone,))
    new_dp = c.fetchone()[0]
    conn.commit()
    conn.close()
    return jsonify({"status": "success", "dp": new_dp, "name": name, "bio": bio})

@app.route('/api/add_contact', methods=['POST'])
def add_contact():
    data = request.json
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO contacts (owner_phone, contact_phone, contact_name, is_blocked) VALUES (?, ?, ?, 0)",
              (data.get('owner'), data.get('contact_phone').strip(), data.get('contact_name').strip()))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})

@app.route('/api/toggle_block', methods=['POST'])
def toggle_block():
    data = request.json
    owner = norm_id(data['owner'])
    target = data['target']
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT is_blocked FROM contacts WHERE owner_phone=? AND contact_phone=?", (owner, target))
    row = c.fetchone()
    new_state = 0 if (row and row[0] == 1) else 1
    c.execute("UPDATE contacts SET is_blocked=? WHERE owner_phone=? AND contact_phone=?", (new_state, owner, target))
    c.execute("SELECT name FROM users WHERE phone=?", (owner,))
    u_row = c.fetchone()
    owner_name = u_row[0] if u_row else owner
    conn.commit()
    conn.close()
    socketio.emit('user_blocked_alert', {'by_phone': owner, 'by_name': owner_name, 'blocked': new_state}, room=target)
    return jsonify({"status": "success", "blocked": new_state})

@app.route('/api/check_blocked_by', methods=['POST'])
def check_blocked_by():
    data = request.json
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT is_blocked FROM contacts WHERE owner_phone=? AND contact_phone=?", (data['target'], data['me']))
    row = c.fetchone()
    conn.close()
    return jsonify({"blocked_by_them": 1 if (row and row[0] == 1) else 0})

@app.route('/api/contact_flags', methods=['POST'])
def contact_flags():
    data = request.json
    col = "is_fav" if data.get('flag') == "fav" else "is_locked"
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(f"SELECT {col} FROM contacts WHERE owner_phone=? AND contact_phone=?", (data['owner'], data['target']))
    row = c.fetchone()
    new_val = 0 if (row and row[0] == 1) else 1
    c.execute(f"UPDATE contacts SET {col}=? WHERE owner_phone=? AND contact_phone=?", (new_val, data['owner'], data['target']))
    conn.commit()
    conn.close()
    return jsonify({"status": "success", "value": new_val})

@app.route('/api/chat_settings', methods=['POST'])
def chat_settings():
    data = request.json
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    if 'pinned_msg' in data:
        c.execute("UPDATE contacts SET pinned_msg=? WHERE owner_phone=? AND contact_phone=?", (data['pinned_msg'], data['owner'], data['target']))
    if 'disappear_sec' in data:
        c.execute("UPDATE contacts SET disappear_sec=? WHERE owner_phone=? AND contact_phone=?", (int(data['disappear_sec']), data['owner'], data['target']))
    c.execute("SELECT COALESCE(pinned_msg, ''), COALESCE(disappear_sec, 0) FROM contacts WHERE owner_phone=? AND contact_phone=?", (data['owner'], data['target']))
    row = c.fetchone()
    conn.commit()
    conn.close()
    return jsonify({"status": "success", "pinned": row[0] if row else "", "disappear": row[1] if row else 0})

@app.route('/api/clear_chat', methods=['POST'])
def clear_chat():
    data = request.json
    u1, u2 = data.get('user1'), data.get('user2')
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("DELETE FROM messages WHERE (sender=? AND receiver=?) OR (sender=? AND receiver=?)", (u1, u2, u2, u1))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})

@app.route('/api/messages', methods=['POST'])
def get_messages():
    data = request.json
    u1, u2 = data.get('user1'), data.get('user2')
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    now_ts = int(time.time())
    c.execute("DELETE FROM messages WHERE expires_at > 0 AND expires_at <= ?", (now_ts,))
    c.execute("UPDATE messages SET is_read=1 WHERE sender=? AND receiver=? AND is_read=0", (u2, u1))
    conn.commit()
    c.execute("SELECT id, sender, receiver, msg_type, content, file_name, reply_to, is_read, is_deleted, COALESCE(reaction, ''), timestamp FROM messages WHERE (sender=? AND receiver=?) OR (sender=? AND receiver=?) ORDER BY id ASC", (u1, u2, u2, u1))
    msgs = [{"id": r[0], "sender": r[1], "receiver": r[2], "type": r[3], "content": r[4], "fileName": r[5] or "", "replyTo": r[6] or "", "isRead": r[7], "isDeleted": r[8], "reaction": r[9], "time": r[10]} for r in c.fetchall()]
    conn.close()
    socketio.emit('messages_read_receipt', {'reader': u1}, room=u2)
    return jsonify({"messages": msgs})

@app.route('/api/send_message', methods=['POST'])
def api_send_message():
    data = request.json
    sender = data.get('sender')
    receiver = data.get('receiver')
    msg_type = data.get('type', 'text')
    content = data.get('content', '')
    file_name = data.get('fileName', '')
    reply_to = data.get('replyTo', '')
    timestamp = datetime.now().strftime("%I:%M %p")
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT COALESCE(disappear_sec, 0) FROM contacts WHERE owner_phone=? AND contact_phone=?", (sender, receiver))
    d_row = c.fetchone()
    d_sec = d_row[0] if d_row else 0
    exp_ts = (int(time.time()) + d_sec) if d_sec > 0 else 0
    c.execute("INSERT INTO messages (sender, receiver, msg_type, content, file_name, reply_to, is_read, is_deleted, reaction, expires_at, timestamp) VALUES (?, ?, ?, ?, ?, ?, 0, 0, '', ?, ?)",
              (sender, receiver, msg_type, content, file_name, reply_to, exp_ts, timestamp))
    msg_id = c.lastrowid
    conn.commit()
    conn.close()
    print("SAVED TO DB:", msg_id, sender, "->", receiver)
    return jsonify({"status": "success", "id": msg_id, "time": timestamp})

@app.route('/api/upload_file', methods=['POST'])
def upload_file():
    if 'file' not in request.files:
        return jsonify({"error": "No file"}), 400
    f = request.files['file']
    orig_name = f.filename
    ext = os.path.splitext(orig_name)[1].lower()
    if orig_name == 'custom_sticker.png':
        mtype = 'sticker'
    elif ext in ['.jpg', '.jpeg', '.png', '.gif', '.webp']:
        mtype = 'image'
    elif ext in ['.mp4', '.webm', '.mov', '.avi', '.mkv']:
        mtype = 'video'
    elif ext in ['.mp3', '.ogg', '.wav'] or orig_name.startswith('voice_'):
        mtype = 'voice'
    else:
        mtype = 'doc'
    safe_name = f"media_{datetime.now().strftime('%Y%m%d%H%M%S%f')}_{orig_name}"
    f.save(os.path.join(app.config['UPLOAD_FOLDER'], safe_name))
    return jsonify({"url": f"/static/uploads/{safe_name}", "type": mtype, "fileName": orig_name})

@app.route('/api/groups', methods=['POST'])
def handle_groups():
    data = request.json
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    if data.get('action') == 'create':
        c.execute("INSERT INTO groups (name, creator_phone) VALUES (?, ?)", (data['name'].strip(), data['creator']))
        gid = c.lastrowid
        members = data.get('members', [])
        if data['creator'] not in members:
            members.append(data['creator'])
        for m in members:
            c.execute("INSERT OR IGNORE INTO group_members (group_id, member_phone) VALUES (?, ?)", (gid, m))
        conn.commit()
        conn.close()
        return jsonify({"status": "success", "group_id": gid})
    else:
        c.execute("SELECT g.id, g.name FROM groups g JOIN group_members gm ON g.id = gm.group_id WHERE gm.member_phone=? ORDER BY g.id DESC", (data['phone'],))
        grps = [{"id": r[0], "name": r[1]} for r in c.fetchall()]
        conn.close()
        return jsonify({"groups": grps})

@app.route('/api/group_messages', methods=['POST'])
def get_group_messages():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT sender_phone, sender_name, msg_type, content, file_name, timestamp FROM group_messages WHERE group_id=? ORDER BY id ASC", (request.json['group_id'],))
    msgs = [{"sender": r[0], "senderName": r[1], "type": r[2], "content": r[3], "fileName": r[4] or "", "time": r[5]} for r in c.fetchall()]
    conn.close()
    return jsonify({"messages": msgs})

@app.route('/api/status', methods=['GET', 'POST'])
def handle_status():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    if request.method == 'POST':
        media_url = ""
        if 'image' in request.files and request.files['image'].filename != '':
            img = request.files['image']
            fname = f"status_{datetime.now().strftime('%Y%m%d%H%M%S%f')}_{img.filename}"
            img.save(os.path.join(app.config['UPLOAD_FOLDER'], fname))
            media_url = f"/static/uploads/{fname}"
        c.execute("INSERT INTO statuses (owner_phone, owner_name, text_content, media_url, created_at) VALUES (?, ?, ?, ?, ?)",
                  (request.form.get('phone'), request.form.get('name'), request.form.get('text', ''), media_url, datetime.now().strftime("%I:%M %p")))
        conn.commit()
        conn.close()
        return jsonify({"status": "success"})
    else:
        c.execute("SELECT id, owner_phone, owner_name, text_content, media_url, created_at FROM statuses ORDER BY id DESC")
        rows = [{"id": r[0], "phone": r[1], "name": r[2], "text": r[3], "media": r[4], "time": r[5]} for r in c.fetchall()]
        conn.close()
        return jsonify({"statuses": rows})

@app.route('/api/channels', methods=['GET', 'POST'])
def handle_channels():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    if request.method == 'POST':
        d = request.json
        c.execute("INSERT INTO channels (name, description, creator_phone) VALUES (?, ?, ?)", (d['name'], d['description'], d['creator_phone']))
        conn.commit()
        conn.close()
        return jsonify({"status": "success"})
    else:
        c.execute("SELECT id, name, description, creator_phone FROM channels ORDER BY id DESC")
        rows = [{"id": r[0], "name": r[1], "description": r[2], "creator": r[3]} for r in c.fetchall()]
        conn.close()
        return jsonify({"channels": rows})

@app.route('/api/channel_posts', methods=['POST'])
def channel_posts():
    d = request.json
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    if d.get('action') == 'add':
        c.execute("INSERT INTO channel_posts (channel_id, sender_name, content, timestamp) VALUES (?, ?, ?, ?)",
                  (d['channel_id'], d['sender_name'], d['content'], datetime.now().strftime("%I:%M %p")))
        conn.commit()
    c.execute("SELECT sender_name, content, timestamp FROM channel_posts WHERE channel_id=? ORDER BY id ASC", (d['channel_id'],))
    posts = [{"sender": r[0], "content": r[1], "time": r[2]} for r in c.fetchall()]
    conn.close()
    return jsonify({"posts": posts})

@socketio.on('register_socket')
def handle_register(data):
    phone = data.get('phone')
    if phone:
        online_users.add(phone)
        join_room(phone)
        emit('user_status_change', {'phone': phone, 'online': True}, broadcast=True)

@socketio.on('typing')
def handle_typing(data):
    emit('display_typing', {'from': data['from'], 'isTyping': data['isTyping']}, room=data['to'])

@socketio.on('mark_read')
def handle_mark_read(data):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("UPDATE messages SET is_read=1 WHERE sender=? AND receiver=?", (data['sender'], data['reader']))
    conn.commit()
    conn.close()
    emit('messages_read_receipt', {'reader': data['reader']}, room=data['sender'])

@socketio.on('delete_message')
def handle_delete_msg(data):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("UPDATE messages SET is_deleted=1, content='This message was deleted', msg_type='text' WHERE id=?", (data['id'],))
    conn.commit()
    conn.close()
    emit('message_deleted', {'id': data['id']}, room=data['peer'])
    emit('message_deleted', {'id': data['id']}, room=data['sender'])

@socketio.on('react_message')
def handle_react_msg(data):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("UPDATE messages SET reaction=? WHERE id=?", (data['emoji'], data['id']))
    conn.commit()
    conn.close()
    emit('message_reacted', {'id': data['id'], 'emoji': data['emoji']}, room=data['peer'])
    emit('message_reacted', {'id': data['id'], 'emoji': data['emoji']}, room=data['sender'])

@socketio.on('private_message')
def handle_private_msg(data):
    if data.get('savedViaHttp'):
        emit('receive_message', data, room=data['receiver'])

@socketio.on('join_group_room')
def handle_join_group(data):
    join_room(f"group_{data.get('group_id')}")

@socketio.on('group_message')
def handle_group_msg(data):
    timestamp = datetime.now().strftime("%I:%M %p")
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("INSERT INTO group_messages (group_id, sender_phone, sender_name, msg_type, content, file_name, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
              (data['group_id'], data['sender'], data['senderName'], data['type'], data['content'], data.get('fileName', ''), timestamp))
    conn.commit()
    conn.close()
    data['time'] = timestamp
    emit('receive_group_message', data, room=f"group_{data['group_id']}")

@socketio.on('call_user')
def call_user(data):
    emit('incoming_call', {'from': data['from'], 'name': data['name'], 'callType': data['callType'], 'offer': data['offer']}, room=data['to'])

@socketio.on('answer_call')
def answer_call(data):
    emit('call_answered', {'answer': data['answer']}, room=data['to'])

@socketio.on('ice_candidate')
def ice_candidate(data):
    emit('ice_candidate', {'candidate': data['candidate']}, room=data['to'])

@socketio.on('end_call')
def end_call(data):
    emit('call_ended', {}, room=data['to'])


@app.route('/api/polls', methods=['POST'])
def handle_polls():
    d = request.json
    action = d.get('action')
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS polls (id INTEGER PRIMARY KEY AUTOINCREMENT, room_type TEXT, room_id TEXT, question TEXT, opt1 TEXT, opt2 TEXT, opt3 TEXT, votes1 INTEGER DEFAULT 0, votes2 INTEGER DEFAULT 0, votes3 INTEGER DEFAULT 0)")
    if action == 'create':
        c.execute("INSERT INTO polls (room_type, room_id, question, opt1, opt2, opt3) VALUES (?, ?, ?, ?, ?, ?)",
                  (d['room_type'], str(d['room_id']), d['question'], d['opt1'], d['opt2'], d.get('opt3', '')))
        conn.commit()
    elif action == 'vote':
        col = f"votes{int(d['option'])}"
        c.execute(f"UPDATE polls SET {col} = {col} + 1 WHERE id=?", (d['poll_id'],))
        conn.commit()
    c.execute("SELECT id, question, opt1, opt2, opt3, votes1, votes2, votes3 FROM polls WHERE room_type=? AND room_id=? ORDER BY id DESC",
              (d['room_type'], str(d['room_id'])))
    rows = [{"id": r[0], "q": r[1], "o1": r[2], "o2": r[3], "o3": r[4], "v1": r[5], "v2": r[6], "v3": r[7]} for r in c.fetchall()]
    conn.close()
    return jsonify({"polls": rows})

@app.route('/api/admin_stats', methods=['GET'])
def admin_stats():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM users"); u_cnt = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM messages"); m_cnt = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM groups"); g_cnt = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM channels"); ch_cnt = c.fetchone()[0]
    c.execute("SELECT phone, name, bio FROM users")
    users_list = [{"phone": r[0], "name": r[1], "bio": r[2]} for r in c.fetchall()]
    conn.close()
    return jsonify({"users": u_cnt, "messages": m_cnt, "groups": g_cnt, "channels": ch_cnt, "user_list": users_list})

@app.route('/api/export_backup', methods=['POST'])
def export_backup():
    phone = request.json.get('phone')
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT sender, receiver, msg_type, content, timestamp FROM messages WHERE sender=? OR receiver=? ORDER BY id ASC", (phone, phone))
    msgs = [{"sender": r[0], "receiver": r[1], "type": r[2], "content": r[3], "time": r[4]} for r in c.fetchall()]
    conn.close()
    return jsonify({"account": phone, "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "total_messages": len(msgs), "messages": msgs})


@app.route('/api/delete_contact', methods=['POST'])
def delete_contact():
    data = request.json
    owner = data.get('owner')
    target = data.get('target')
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("DELETE FROM contacts WHERE owner_phone=? AND contact_phone=?", (owner, target))
    c.execute("DELETE FROM messages WHERE (sender=? AND receiver=?) OR (sender=? AND receiver=?)", (owner, target, target, owner))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})


@app.route('/api/communities', methods=['GET', 'POST'])
def handle_communities():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS communities (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, description TEXT, creator_phone TEXT)")
    if request.method == 'POST':
        d = request.json
        c.execute("INSERT INTO communities (name, description, creator_phone) VALUES (?, ?, ?)",
                  (d['name'].strip(), d.get('description', '').strip(), d['creator_phone']))
        conn.commit()
        conn.close()
        return jsonify({"status": "success"})
    else:
        c.execute("SELECT id, name, description, creator_phone FROM communities ORDER BY id DESC")
        rows = [{"id": r[0], "name": r[1], "description": r[2], "creator": r[3]} for r in c.fetchall()]
        conn.close()
        return jsonify({"communities": rows})

@app.route('/api/custom_lists', methods=['POST'])
def handle_custom_lists():
    d = request.json
    action = d.get('action')
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS custom_lists (id INTEGER PRIMARY KEY AUTOINCREMENT, owner_phone TEXT, list_name TEXT, members_json TEXT)")
    if action == 'create':
        c.execute("INSERT INTO custom_lists (owner_phone, list_name, members_json) VALUES (?, ?, ?)",
                  (d['owner'], d['list_name'].strip(), d['members']))
        conn.commit()
    c.execute("SELECT id, list_name, members_json FROM custom_lists WHERE owner_phone=? ORDER BY id DESC", (d['owner'],))
    rows = [{"id": r[0], "name": r[1], "members": r[2]} for r in c.fetchall()]
    conn.close()
    return jsonify({"lists": rows})







@app.route('/api/tts', methods=['POST'])
def api_tts():
    import urllib.request
    import urllib.parse
    text = request.json.get('text', '').strip()
    if not text:
        return jsonify({"url": ""})
    roman_keys = {'kya', 'kia', 'kaise', 'kaisa', 'hai', 'hain', 'mera', 'meri', 'tum', 'aap', 'waqt', 'salam', 'assalam', 'walekum', 'alaikum', 'hal', 'haal', 'bilkul', 'theek', 'shukriya', 'main', 'hoon', 'batao', 'alhamdulillah', 'khairiyat', 'sunayein'}
    words = set(text.lower().replace('?', '').replace('!', '').replace('.', '').split())
    has_urdu = any('\u0600' <= ch <= '\u06FF' for ch in text)
    lang = 'ur' if has_urdu else ('hi' if len(words.intersection(roman_keys)) > 0 else 'en')

    short_text = text[:190]
    tts_url = f"https://google.com{urllib.parse.quote(short_text)}&tl={lang}&client=tw-ob"
    fname = f"tts_{datetime.now().strftime('%Y%m%d%H%M%S%f')}.mp3"
    save_path = os.path.join(app.config['UPLOAD_FOLDER'], fname)
    try:
        req = urllib.request.Request(tts_url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=10) as resp:
            with open(save_path, 'wb') as out:
                out.write(resp.read())
        return jsonify({"url": f"/static/uploads/{fname}"})
    except Exception:
        return jsonify({"url": ""})







@app.route('/api/ai_chat', methods=['POST'])
def ai_chat():
    import urllib.request
    import urllib.parse
    import ssl
    import json
    import re

    data = request.json
    q = data.get('prompt', '').strip()
    user_phone = data.get('phone', '').strip()
    gemini_key = data.get('gemini_key', '').strip()
    ql = q.lower()
    words = set(re.findall(r'\b\w+\b', ql))
    now_str = datetime.now().strftime('%I:%M %p, %A, %d %b %Y')
    ts = datetime.now().strftime("%I:%M %p")

    ctx = ssl._create_unverified_context()
    ans = ""

    sys_instruction = (
        "You are PakAI, a super-intelligent, warm, natural human-like AI advisor inside NexaChat Messenger. "
        "You have complete knowledge of the entire world, everyday conversations, games (GTA, PUBG, Free Fire), mobile phones, technology, and NexaChat features. "
        "IMPORTANT: Always reply in the EXACT SAME LANGUAGE the user used (if English -> reply in natural English; if Roman Urdu -> reply in natural Roman Urdu; if Urdu script -> reply in Urdu script; if Arabic/Hindi -> reply in that language). "
        "Never say 'I searched Wikipedia' or repeat the user's question—just answer naturally like a real smart human!"
    )

    # 1. Primary: Official Google Gemini API (Exact same intelligence as Google Assistant/Gemini)
    if gemini_key:
        try:
            g_url = f"https://googleapis.com{gemini_key}"
            g_body = json.dumps({
                "system_instruction": {"parts": [{"text": sys_instruction}]},
                "contents": [{"parts": [{"text": q}]}]
            }).encode('utf-8')
            g_req = urllib.request.Request(g_url, data=g_body, headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(g_req, timeout=15, context=ctx) as g_resp:
                g_data = json.loads(g_resp.read().decode('utf-8'))
                ans = g_data['candidates'][0]['content']['parts'][0]['text'].strip()
        except Exception:
            ans = ""

    # 2. Secondary: Free OpenAI/Llama compatible endpoint via Pollinations POST
    if not ans:
        try:
            p_body = json.dumps({
                "messages": [
                    {"role": "system", "content": sys_instruction},
                    {"role": "user", "content": q}
                ],
                "model": "openai"
            }).encode('utf-8')
            p_req = urllib.request.Request("https://pollinations.ai", data=p_body, headers={'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(p_req, timeout=12, context=ctx) as p_resp:
                p_data = json.loads(p_resp.read().decode('utf-8'))
                ans = p_data['choices'][0]['message']['content'].strip()
        except Exception:
            ans = ""

    # 3. Clean Knowledge & Everyday Human Fallback (No "Wikipedia" mention!)
    if not ans:
        has_urdu = any('\u0600' <= ch <= '\u06FF' for ch in q)
        roman_urdu = {'kya', 'kia', 'kaise', 'kaisa', 'kaisi', 'hai', 'hain', 'mera', 'meri', 'tum', 'aap', 'waqt', 'salam', 'assalam', 'walekum', 'hal', 'haal', 'kar', 'rahe', 'kyun', 'kahan', 'kab', 'kaun', 'bhai', 'yaar', 'acha', 'theek'}
        is_ur = has_urdu or len(words.intersection(roman_urdu)) > 0

        if 'can you speak' in ql or 'do you speak' in ql:
            ans = "Yes! I can speak and understand English, Urdu, Roman Urdu, Arabic, Hindi, and many other languages. You can talk to me by typing or using the microphone!"
        elif any(w in ql for w in ['kar rahe', 'kr rahe', 'ho raha', 'what are you doing']):
            ans = "Bas aap se pyari si baat-cheet kar raha hoon! Aap sunayein aaj kya chal raha hai?" if is_ur else "Just chatting with you! What are you up to today?"
        elif words.intersection({'hal', 'haal', 'kaise', 'kaisa', 'kaisi'}) or 'how are you' in ql:
            ans = "Alhamdulillah main bilkul theek hoon! Aap batayein aap kaise hain?" if is_ur else "I'm doing great, thank you! How are you doing today?"
        elif words.intersection({'salam', 'assalam', 'walekum', 'hi', 'hello', 'hey'}):
            ans = "Wa Alaikum Assalam! Main bilkul theek hoon, bataiye aaj main aapki kya madad kar sakta hoon?" if is_ur else "Hi there! How can I help you today?"
        elif words.intersection({'time', 'waqt', 'date', 'tarikh'}):
            ans = f"Abhi {now_str} ho rahe hain." if is_ur else f"It is currently {now_str}."
        else:
            # Silent background knowledge lookup without saying "Wikipedia"
            try:
                clean_q = re.sub(r'\b(ke bare mai batao|ke bare mein|what is|who is|tell me about)\b', '', ql).strip()
                s_url = f"https://wikipedia.org{urllib.parse.quote(clean_q)}&format=json&utf8=1"
                s_req = urllib.request.Request(s_url, headers={'User-Agent': 'NexaChat/2.0'})
                with urllib.request.urlopen(s_req, timeout=8, context=ctx) as s_resp:
                    s_res = json.loads(s_resp.read().decode('utf-8')).get('query', {}).get('search', [])
                    if s_res:
                        title = s_res[0]['title']
                        sum_url = f"https://wikipedia.org{urllib.parse.quote(title.replace(' ', '_'))}"
                        sum_req = urllib.request.Request(sum_url, headers={'User-Agent': 'NexaChat/2.0'})
                        with urllib.request.urlopen(sum_req, timeout=8, context=ctx) as sum_resp:
                            ans = json.loads(sum_resp.read().decode('utf-8')).get('extract', '').strip()
            except Exception:
                pass
        if not ans:
            ans = "Zaroor! Is baare mein thora aur batayein taake main aapko mukammal aur sahi jawab de sakoon." if is_ur else "Sure! Tell me a bit more so I can give you the best answer."

    if user_phone:
        conn = sqlite3.connect(DB_NAME)
        c = conn.cursor()
        c.execute("INSERT INTO messages (sender, receiver, msg_type, content, file_name, reply_to, is_read, is_deleted, reaction, expires_at, timestamp) VALUES (?, 'pakai_bot', 'text', ?, '', '', 1, 0, '', 0, ?)",
                  (user_phone, q, ts))
        c.execute("INSERT INTO messages (sender, receiver, msg_type, content, file_name, reply_to, is_read, is_deleted, reaction, expires_at, timestamp) VALUES ('pakai_bot', ?, 'text', ?, '', '', 1, 0, '', 0, ?)",
                  (user_phone, ans, ts))
        conn.commit()
        conn.close()

    return jsonify({"reply": ans, "time": ts})



@app.route('/privacy-policy')
def privacy_policy_page():
    return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Privacy Policy - NexaChat</title>
    <style>
        body { font-family: 'Segoe UI', Arial, sans-serif; background: #0f172a; color: #f8fafc; line-height: 1.75; margin: 0; padding: 0; }
        .container { max-width: 820px; margin: 40px auto; background: #1e293b; padding: 36px; border-radius: 18px; border: 1px solid #334155; box-shadow: 0 12px 35px rgba(0,0,0,0.5); }
        h1 { color: #38bdf8; margin-top: 0; border-bottom: 1px solid #334155; padding-bottom: 14px; }
        h2 { color: #10b981; margin-top: 26px; font-size: 19px; }
        p, li { color: #cbd5e1; font-size: 15px; }
        .badge { display: inline-block; background: #2563eb; color: white; padding: 4px 12px; border-radius: 20px; font-size: 12px; font-weight: bold; margin-bottom: 12px; }
        .footer { margin-top: 32px; padding-top: 16px; border-top: 1px solid #334155; font-size: 13px; color: #94a3b8; text-align: center; }
    </style>
</head>
<body>
    <div class="container">
        <span class="badge">Official Legal Document</span>
        <h1>NexaChat Privacy Policy & Terms of Service</h1>
        <p><strong>Effective Date:</strong> December 28, 2026 &nbsp;|&nbsp; <strong>App Name:</strong> NexaChat Messenger</p>
        <p>Welcome to <strong>NexaChat</strong>. Your privacy and personal data security are our highest priority. This Privacy Policy explains how NexaChat collects, uses, protects, and handles information when you use our mobile application and web services.</p>

        <h2>1. Information We Collect</h2>
        <ul>
            <li><strong>Account Information:</strong> When you create a NexaChat account, we collect your chosen display name, username, phone number or Gmail address, optional profile photo, and bio.</li>
            <li><strong>Messages & Media:</strong> Text messages, voice notes, photos, videos, stickers, documents, polls, and status updates are transmitted securely to deliver real-time communication between you and your selected contacts.</li>
            <li><strong>Contacts List:</strong> Contact numbers or emails you manually add are stored solely to display your personal chat list. We never sell or rent your contact list to third parties.</li>
        </ul>

        <h2>2. Device Permissions (Camera, Microphone & Location)</h2>
        <ul>
            <li><strong>Microphone:</strong> Used only when you record voice notes or participate in voice and video calls.</li>
            <li><strong>Camera:</strong> Used only when you capture photos/videos or engage in live video calls.</li>
            <li><strong>Location:</strong> Used strictly when you voluntarily tap "Share Live Location" inside a conversation.</li>
        </ul>

        <h2>3. End-to-End Encryption & Security Controls</h2>
        <p>NexaChat provides built-in security features including peer-to-peer encrypted WebRTC voice and video calls, App Lock password protection, Secret Code Locked Chats, and Disappearing Messages that automatically delete after your chosen timer expires.</p>

        <h2>4. Data Retention & User Control</h2>
        <p>You maintain complete ownership of your data. At any time inside NexaChat Settings, you can clear individual chats, delete messages for everyone, delete contacts permanently, block users, or export a full backup of your account information.</p>

        <h2>5. Children's Privacy</h2>
        <p>NexaChat does not knowingly collect personal information from children under the age of 13. If you believe a child has provided personal data, please contact us immediately for removal.</p>

        <h2>6. Changes to This Privacy Policy</h2>
        <p>We may update this Privacy Policy periodically to reflect new features or legal requirements. Updates will be posted directly on this page with a revised effective date.</p>

        <h2>7. Contact & Support</h2>
        <p>If you have any questions regarding this Privacy Policy or data protection, please reach out through the <strong>Help & Feedback</strong> section inside the NexaChat app.</p>

        <div class="footer">&copy; 2026 NexaChat Messenger. All Rights Reserved.</div>
    </div>
</body>
</html>"""



# --- LINKED DEVICES (WHATSAPP WEB STYLE PAIRING & DEVICE LIST) ---
LINKED_SESSIONS = {}

@app.route('/api/linked_devices/request_code', methods=['POST'])
def request_link_code():
    import random
    code = str(random.randint(100000, 999999))
    device_name = request.json.get('device_name', 'Desktop / Laptop Browser')
    LINKED_SESSIONS[code] = {
        'status': 'waiting',
        'device_name': device_name,
        'created_at': datetime.now().strftime("%I:%M %p, %d %b")
    }
    return jsonify({"code": code})

@app.route('/api/linked_devices/approve', methods=['POST'])
def approve_link_code():
    data = request.json
    code = str(data.get('code', '')).strip()
    user_info = data.get('user', {})
    if code not in LINKED_SESSIONS:
        return jsonify({"status": "error", "message": "Invalid or expired Pairing Code!"})
    LINKED_SESSIONS[code]['status'] = 'approved'
    LINKED_SESSIONS[code]['user'] = user_info

    # Save linked device in SQLite DB so user can view & manage linked devices
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS linked_devices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_phone TEXT,
        device_code TEXT,
        device_name TEXT,
        linked_at TEXT
    )""")
    c.execute("INSERT INTO linked_devices (owner_phone, device_code, device_name, linked_at) VALUES (?, ?, ?, ?)",
              (user_info.get('phone', ''), code, LINKED_SESSIONS[code]['device_name'], datetime.now().strftime("%d %b %Y, %I:%M %p")))
    conn.commit()
    conn.close()
    return jsonify({"status": "success", "device_name": LINKED_SESSIONS[code]['device_name']})

@app.route('/api/linked_devices/check/<code>', methods=['GET'])
def check_link_status(code):
    sess = LINKED_SESSIONS.get(str(code).strip())
    if not sess:
        return jsonify({"status": "expired"})
    if sess['status'] == 'approved':
        return jsonify({"status": "approved", "user": sess['user']})
    return jsonify({"status": "waiting"})

@app.route('/api/linked_devices/list', methods=['POST'])
def list_linked_devices():
    phone = request.json.get('phone', '')
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS linked_devices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_phone TEXT,
        device_code TEXT,
        device_name TEXT,
        linked_at TEXT
    )""")
    c.execute("SELECT id, device_code, device_name, linked_at FROM linked_devices WHERE owner_phone=? ORDER BY id DESC", (phone,))
    rows = [{"id": r[0], "code": r[1], "device_name": r[2], "linked_at": r[3]} for r in c.fetchall()]
    conn.close()
    return jsonify({"devices": rows})

@app.route('/api/linked_devices/remove', methods=['POST'])
def remove_linked_device():
    dev_id = request.json.get('id')
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("DELETE FROM linked_devices WHERE id=?", (dev_id,))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})



@app.route('/api/linked_devices/request_by_phone', methods=['POST'])
def request_link_by_phone():
    import random
    data = request.json
    target_phone = norm_id(data.get('phone', '')) if 'norm_id' in globals() else data.get('phone', '').strip()
    dev_name = data.get('device_name', 'New Computer / Device')
    code = str(random.randint(100000, 999999))
    LINKED_SESSIONS[code] = {
        'status': 'waiting',
        'device_name': dev_name,
        'created_at': datetime.now().strftime("%I:%M %p, %d %b")
    }
    # Send real-time approval notification to the user's primary phone!
    socketio.emit('device_link_notification', {
        'code': code,
        'device_name': dev_name,
        'target_phone': target_phone
    }, room=target_phone)
    return jsonify({"status": "sent", "code": code})



# --- WORKING HELP & FEEDBACK DATABASE INBOX ---
@app.route('/api/feedback/submit', methods=['POST'])
def submit_user_feedback():
    data = request.json
    sender_name = data.get('name', 'User')
    sender_phone = data.get('phone', '')
    msg_text = data.get('message', '').strip()
    if not msg_text:
        return jsonify({"status": "error", "message": "Empty feedback"})
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS user_feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender_name TEXT,
        sender_phone TEXT,
        message TEXT,
        created_at TEXT
    )""")
    c.execute("INSERT INTO user_feedback (sender_name, sender_phone, message, created_at) VALUES (?, ?, ?, ?)",
              (sender_name, sender_phone, msg_text, datetime.now().strftime("%d %b %Y, %I:%M %p")))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})

@app.route('/api/feedback/list', methods=['GET'])
def list_user_feedback():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS user_feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender_name TEXT,
        sender_phone TEXT,
        message TEXT,
        created_at TEXT
    )""")
    c.execute("SELECT id, sender_name, sender_phone, message, created_at FROM user_feedback ORDER BY id DESC LIMIT 50")
    rows = [{"id": r[0], "name": r[1], "phone": r[2], "message": r[3], "time": r[4]} for r in c.fetchall()]
    conn.close()
    return jsonify({"feedbacks": rows})



@app.route('/admin-feedback')
def admin_feedback_viewer():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS user_feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender_name TEXT,
        sender_phone TEXT,
        message TEXT,
        created_at TEXT
    )""")
    c.execute("SELECT id, sender_name, sender_phone, message, created_at FROM user_feedback ORDER BY id DESC")
    rows = c.fetchall()
    conn.close()
    items_html = "".join([
        f"<div style='background:#1e293b;padding:14px;border-radius:12px;margin-bottom:10px;border:1px solid #334155;'>"
        f"<strong style='color:#38bdf8;'>👤 {r[1]} ({r[2]})</strong> <span style='color:#94a3b8;font-size:12px;'>• {r[4]}</span>"
        f"<p style='margin:8px 0 0 0;color:#f8fafc;'>{r[3]}</p></div>"
        for r in rows
    ]) or "<p style='color:#94a3b8;'>No feedback received yet.</p>"
    return f"<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'><title>NexaChat Admin Feedback</title></head><body style='background:#0f172a;color:white;font-family:sans-serif;padding:24px;max-width:700px;margin:auto;'><h2>📬 NexaChat User Feedback Inbox</h2>{items_html}</body></html>"



@app.route('/api/profile/save_dp_b64', methods=['POST'])
def save_profile_dp_b64():
    data = request.json
    phone = norm_id(data.get('phone', '')) if 'norm_id' in globals() else data.get('phone', '').strip()
    name = data.get('name', '').strip()
    bio = data.get('bio', '').strip()
    pin = data.get('pin', '').strip()
    dp_data = data.get('dp_data', '')
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    if dp_data:
        c.execute("UPDATE users SET name=?, bio=?, pin=?, dp=? WHERE phone=?", (name, bio, pin, dp_data, phone))
    else:
        c.execute("UPDATE users SET name=?, bio=?, pin=? WHERE phone=?", (name, bio, pin, phone))
    c.execute("SELECT name, phone, bio, dp, pin FROM users WHERE phone=?", (phone,))
    row = c.fetchone()
    conn.commit()
    conn.close()
    if row:
        return jsonify({"status": "success", "name": row[0], "phone": row[1], "bio": row[2], "dp": row[3], "pin": row[4]})
    return jsonify({"status": "error"})



# --- V70: NEXACHAT OFFICIAL VERIFIED UPDATES CHANNEL & BROADCAST ---
ADMIN_BROADCAST_PIN = "7860"

def ensure_official_channel():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS official_announcements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT,
        message TEXT,
        update_link TEXT,
        created_at TEXT
    )""")
    c.execute("SELECT COUNT(*) FROM official_announcements")
    if c.fetchone()[0] == 0:
        c.execute("INSERT INTO official_announcements (title, message, update_link, created_at) VALUES (?, ?, ?, ?)",
                  ("Welcome to NexaChat Official ✅", "Official announcements, new features, and app updates from the NexaChat Team will appear here!", "", datetime.now().strftime("%d %b %Y, %I:%M %p")))
    conn.commit()
    conn.close()

@app.route('/api/official_updates/list', methods=['GET'])
def list_official_updates():
    ensure_official_channel()
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT id, title, message, update_link, created_at FROM official_announcements ORDER BY id DESC LIMIT 30")
    rows = [{"id": r[0], "title": r[1], "message": r[2], "link": r[3], "time": r[4]} for r in c.fetchall()]
    conn.close()
    return jsonify({"updates": rows})

@app.route('/api/official_updates/publish', methods=['POST'])
def publish_official_update():
    ensure_official_channel()
    data = request.json
    pin = str(data.get('admin_pin', '')).strip()
    if pin != ADMIN_BROADCAST_PIN:
        return jsonify({"status": "error", "message": "Invalid Admin Broadcast PIN!"})
    title = data.get('title', 'New App Update 🚀').strip()
    msg = data.get('message', '').strip()
    link = data.get('link', '').strip()
    if not msg:
        return jsonify({"status": "error", "message": "Message cannot be empty!"})
    ts = datetime.now().strftime("%d %b %Y, %I:%M %p")
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("INSERT INTO official_announcements (title, message, update_link, created_at) VALUES (?, ?, ?, ?)",
              (title, msg, link, ts))
    new_id = c.lastrowid
    conn.commit()
    conn.close()
    socketio.emit('nexa_official_broadcast', {"id": new_id, "title": title, "message": msg, "link": link, "time": ts})
    return jsonify({"status": "success"})



# --- V74: HYBRID HTTP + SOCKET WEBRTC CALL SIGNALING (100% WORKING ACROSS MOBILES) ---
CALL_SIGNALS_QUEUE = {}

@app.route('/api/call_signal/send', methods=['POST'])
def send_call_signal_http():
    data = request.json
    to_phone = norm_id(data.get('to', '')) if 'norm_id' in globals() else data.get('to', '').strip()
    if not to_phone:
        return jsonify({"status": "error"})
    CALL_SIGNALS_QUEUE.setdefault(to_phone, []).append(data)
    # Keep queue trimmed to last 20 signals per user
    CALL_SIGNALS_QUEUE[to_phone] = CALL_SIGNALS_QUEUE[to_phone][-20:]
    event_name = data.get('event', '')
    if event_name:
        socketio.emit(event_name, data, room=to_phone)
    return jsonify({"status": "ok"})

@app.route('/api/call_signal/poll', methods=['POST'])
def poll_call_signals_http():
    phone = norm_id(request.json.get('phone', '')) if 'norm_id' in globals() else request.json.get('phone', '').strip()
    items = CALL_SIGNALS_QUEUE.pop(phone, [])
    return jsonify({"signals": items})
@app.route('/manifest.json')
def manifest():
    return jsonify({
        "name": "NexaChat",
        "short_name": "NexaChat",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0b141a",
        "theme_color": "#00a884",
        "icons": [
            {
                "src": "/static/icon.png",
                "sizes": "512x512",
                "type": "image/png"
            }
        ]
    })

@app.route('/sw.js')
def service_worker():
    return "self.addEventListener('fetch', function(e) {});", 200, {'Content-Type': 'application/javascript'}

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=5000, debug=True)
