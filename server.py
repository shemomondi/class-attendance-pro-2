import sqlite3
import json
import os
import random
import string
from datetime import datetime, timedelta
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from flask_socketio import SocketIO, emit

app = Flask(__name__)
app.config['SECRET_KEY'] = 'secret!'
CORS(app)
socketio = SocketIO(app, cors_allowed_origins="*")

DB_PATH = 'attendance.db'

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    
    # Create tables if they don't exist
    cursor.execute('''CREATE TABLE IF NOT EXISTS students (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        admission_number TEXT UNIQUE NOT NULL
    )''')
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS units (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        lecturer TEXT NOT NULL
    )''')
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS lessons (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        unit_id INTEGER NOT NULL,
        venue TEXT NOT NULL,
        duration INTEGER NOT NULL,
        start_time TEXT NOT NULL,
        end_time TEXT,
        scheduled_start TEXT,
        scheduled_end TEXT,
        lecturer_otp TEXT,
        lecturer_present INTEGER DEFAULT 0,
        otp_enabled INTEGER DEFAULT 0,
        FOREIGN KEY (unit_id) REFERENCES units (id)
    )''')
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS attendance (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        lesson_id INTEGER NOT NULL,
        student_id INTEGER NOT NULL,
        otp TEXT NOT NULL,
        status TEXT DEFAULT 'pending',
        marked_at TEXT,
        FOREIGN KEY (lesson_id) REFERENCES lessons (id),
        FOREIGN KEY (student_id) REFERENCES students (id)
    )''')
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )''')
    
    # Initial settings
    cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('license_expiry', ?)", 
                  [(datetime.now() + timedelta(days=365)).isoformat()])
    cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('rep_name', 'Class Rep')")
    
    # Migrations (Add missing columns)
    try:
        cursor.execute("ALTER TABLE lessons ADD COLUMN end_time TEXT")
    except: pass
    try:
        cursor.execute("ALTER TABLE lessons ADD COLUMN scheduled_start TEXT")
    except: pass
    try:
        cursor.execute("ALTER TABLE lessons ADD COLUMN scheduled_end TEXT")
    except: pass
    try:
        cursor.execute("ALTER TABLE lessons ADD COLUMN lecturer_otp TEXT")
    except: pass
    try:
        cursor.execute("ALTER TABLE lessons ADD COLUMN lecturer_present INTEGER DEFAULT 0")
    except: pass
    try:
        cursor.execute("ALTER TABLE lessons ADD COLUMN otp_enabled INTEGER DEFAULT 0")
    except: pass

    conn.commit()
    conn.close()

def generate_otp(length=6):
    return ''.join(random.choices(string.digits, k=length))

@app.route('/api/students', methods=['GET', 'POST'])
def students():
    conn = get_db()
    if request.method == 'GET':
        students = conn.execute('SELECT * FROM students ORDER BY name ASC').fetchall()
        return jsonify([dict(row) for row in students])
    else:
        data = request.json
        try:
            cursor = conn.execute('INSERT INTO students (name, admission_number) VALUES (?, ?)', 
                                (data['name'], data['admission_number']))
            conn.commit()
            return jsonify({'id': cursor.lastrowid})
        except:
            return jsonify({'error': 'Admission number already exists'}), 400
        finally:
            conn.close()

@app.route('/api/students/<int:id>', methods=['PUT', 'DELETE'])
def student_detail(id):
    conn = get_db()
    if request.method == 'PUT':
        data = request.json
        try:
            conn.execute('UPDATE students SET name = ?, admission_number = ? WHERE id = ?',
                        (data['name'], data['admission_number'], id))
            conn.commit()
            return jsonify({'success': True})
        except:
            return jsonify({'error': 'Admission number already exists'}), 400
    else:
        conn.execute('DELETE FROM attendance WHERE student_id = ?', (id,))
        conn.execute('DELETE FROM students WHERE id = ?', (id,))
        conn.commit()
        return jsonify({'success': True})
    conn.close()

@app.route('/api/units', methods=['GET', 'POST'])
def units():
    conn = get_db()
    if request.method == 'GET':
        units = conn.execute('SELECT * FROM units ORDER BY name ASC').fetchall()
        return jsonify([dict(row) for row in units])
    else:
        data = request.json
        cursor = conn.execute('INSERT INTO units (name, lecturer) VALUES (?, ?)', 
                            (data['name'], data['lecturer']))
        conn.commit()
        return jsonify({'id': cursor.lastrowid})
    conn.close()

@app.route('/api/units/<int:id>', methods=['PUT', 'DELETE'])
def unit_detail(id):
    conn = get_db()
    if request.method == 'PUT':
        data = request.json
        conn.execute('UPDATE units SET name = ?, lecturer = ? WHERE id = ?',
                    (data['name'], data['lecturer'], id))
        conn.commit()
        return jsonify({'success': True})
    else:
        lessons = conn.execute('SELECT id FROM lessons WHERE unit_id = ?', (id,)).fetchall()
        for lesson in lessons:
            conn.execute('DELETE FROM attendance WHERE lesson_id = ?', (lesson['id'],))
        conn.execute('DELETE FROM lessons WHERE unit_id = ?', (id,))
        conn.execute('DELETE FROM units WHERE id = ?', (id,))
        conn.commit()
        return jsonify({'success': True})
    conn.close()

@app.route('/api/lessons/active', methods=['GET'])
def active_lesson():
    conn = get_db()
    lesson = conn.execute('''
        SELECT l.*, u.name as unit_name, u.lecturer 
        FROM lessons l 
        JOIN units u ON l.unit_id = u.id 
        ORDER BY l.id DESC LIMIT 1
    ''').fetchone()
    
    if not lesson:
        return jsonify(None)
    
    lesson_dict = dict(lesson)
    attendance = conn.execute('''
        SELECT a.*, s.name as student_name, s.admission_number 
        FROM attendance a 
        JOIN students s ON a.student_id = s.id 
        WHERE a.lesson_id = ?
    ''', (lesson['id'],)).fetchall()
    
    lesson_dict['attendance'] = [dict(row) for row in attendance]
    conn.close()
    return jsonify(lesson_dict)

@app.route('/api/lessons/start', methods=['POST'])
def start_lesson():
    data = request.json
    conn = get_db()
    now = datetime.now()
    end_time = now + timedelta(minutes=int(data['duration']))
    
    cursor = conn.execute('''
        INSERT INTO lessons (unit_id, venue, duration, start_time, end_time, scheduled_start, scheduled_end, lecturer_otp)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (data['unit_id'], data['venue'], data['duration'], now.isoformat(), end_time.isoformat(), 
          data['scheduled_start'], data['scheduled_end'], generate_otp()))
    
    lesson_id = cursor.lastrowid
    
    students = conn.execute('SELECT id FROM students').fetchall()
    for s in students:
        conn.execute('INSERT INTO attendance (lesson_id, student_id, otp) VALUES (?, ?, ?)',
                    (lesson_id, s['id'], generate_otp()))
    
    conn.commit()
    conn.close()
    socketio.emit('lesson-started', {'lessonId': lesson_id})
    return jsonify({'id': lesson_id})

@app.route('/api/lessons/restart', methods=['POST'])
def restart_lesson():
    conn = get_db()
    lesson = conn.execute('SELECT id FROM lessons ORDER BY id DESC LIMIT 1').fetchone()
    if lesson:
        conn.execute("UPDATE attendance SET status = 'pending', marked_at = NULL WHERE lesson_id = ?", (lesson['id'],))
        conn.execute("UPDATE lessons SET lecturer_present = 0, otp_enabled = 0 WHERE id = ?", (lesson['id'],))
        conn.commit()
        socketio.emit('lesson-restarted', {'lessonId': lesson['id']})
    conn.close()
    return jsonify({'success': True})

@app.route('/api/lessons/enable-otp', methods=['POST'])
def enable_otp():
    conn = get_db()
    lesson = conn.execute('SELECT id FROM lessons ORDER BY id DESC LIMIT 1').fetchone()
    if lesson:
        conn.execute("UPDATE lessons SET otp_enabled = 1 WHERE id = ?", (lesson['id'],))
        conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/attendance/mark', methods=['POST'])
def mark_attendance():
    data = request.json
    conn = get_db()
    
    # Check if lecturer OTP
    lesson = conn.execute('SELECT * FROM lessons WHERE id = ?', (data['lesson_id'],)).fetchone()
    if not lesson:
        return jsonify({'error': 'Lesson not found'}), 404
        
    if data.get('is_lecturer'):
        if data['otp'] == lesson['lecturer_otp']:
            conn.execute('UPDATE lessons SET lecturer_present = 1 WHERE id = ?', (data['lesson_id'],))
            conn.commit()
            socketio.emit('attendance-updated', {'type': 'lecturer', 'status': 'present'})
            return jsonify({'success': True})
        return jsonify({'error': 'Invalid Lecturer OTP'}), 400

    # Student OTP
    record = conn.execute('SELECT * FROM attendance WHERE lesson_id = ? AND student_id = ? AND otp = ?',
                         (data['lesson_id'], data['student_id'], data['otp'])).fetchone()
    
    if not record:
        return jsonify({'error': 'Invalid OTP'}), 400
    if record['status'] == 'present':
        return jsonify({'error': 'Already marked present'}), 400
        
    conn.execute("UPDATE attendance SET status = 'present', marked_at = ? WHERE id = ?",
                (datetime.now().isoformat(), record['id']))
    conn.commit()
    conn.close()
    
    socketio.emit('attendance-updated', {'lessonId': data['lesson_id'], 'studentId': data['student_id'], 'status': 'present'})
    return jsonify({'success': True})

@app.route('/api/license/status')
def license_status():
    conn = get_db()
    license = conn.execute("SELECT value FROM settings WHERE key = 'license_expiry'").fetchone()
    expiry = datetime.fromisoformat(license['value'])
    now = datetime.now()
    days_left = (expiry - now).days
    return jsonify({
        'isValid': now < expiry,
        'daysLeft': max(0, days_left),
        'expiry': license['value']
    })

@app.route('/api/settings/rep-name', methods=['GET', 'POST'])
def rep_name():
    conn = get_db()
    if request.method == 'GET':
        setting = conn.execute("SELECT value FROM settings WHERE key = 'rep_name'").fetchone()
        return jsonify({'name': setting['value'] if setting else ''})
    else:
        data = request.json
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('rep_name', ?)", (data['name'],))
        conn.commit()
        return jsonify({'success': True})

# Serve static files (Frontend)
@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve(path):
    if path != "" and os.path.exists("dist/" + path):
        return send_from_directory('dist', path)
    else:
        return send_from_directory('dist', 'index.html')

if __name__ == '__main__':
    init_db()
    print("Python Server running on http://0.0.0.0:3000")
    socketio.run(app, host='0.0.0.0', port=3000, debug=True)
