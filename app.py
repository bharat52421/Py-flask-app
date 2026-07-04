import os
import sys
import sqlite3
import webbrowser
from functools import wraps
from datetime import datetime
from threading import Timer
from flask import Flask, render_template, request, redirect, url_for, flash, session
from werkzeug.security import generate_password_hash, check_password_hash

# Configure paths for PyInstaller environment
if getattr(sys, 'frozen', False):
    template_folder = os.path.join(sys._MEIPASS, 'templates')
    static_folder = os.path.join(sys._MEIPASS, 'static')
    db_directory = os.path.dirname(sys.executable)
else:
    template_folder = 'templates'
    static_folder = 'static'
    db_directory = os.path.dirname(os.path.abspath(__file__))

DATABASE = os.path.join(db_directory, 'hospital_billing.db')

app = Flask(__name__, template_folder=template_folder, static_folder=static_folder)
app.secret_key = 'hospital_billing_secret_key_change_me'

def get_db_connection():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    # Users Table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL
        )
    ''')

    # Insert default admin user if no users exist
    existing = cursor.execute('SELECT COUNT(*) FROM users').fetchone()[0]
    if existing == 0:
        cursor.execute(
            'INSERT INTO users (username, password_hash) VALUES (?, ?)',
            ('admin', generate_password_hash('admin'))
        )
    
    # Patients Table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS patients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            age INTEGER,
            gender TEXT,
            phone TEXT,
            address TEXT,
            status TEXT DEFAULT 'Admitted',
            admitted_date TEXT,
            discharge_date TEXT
        )
    ''')
    
    # Charges Table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS charges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER,
            category TEXT, -- 'Room', 'Nursing', 'ICU', 'Medicines', 'Other'
            description TEXT,
            amount REAL,
            date TEXT,
            FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
        )
    ''')
    
    # Deposits Table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS deposits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER,
            amount REAL,
            date TEXT,
            payment_mode TEXT,
            FOREIGN KEY(patient_id) REFERENCES patients(id) ON DELETE CASCADE
        )
    ''')
    conn.commit()
    conn.close()

# Context processor to expose current time to templates
@app.context_processor
def inject_now():
    return {'now': datetime.utcnow()}

@app.template_filter('format_date')
def format_date(value):
    if not value:
        return ''
    try:
        dt = datetime.strptime(value, '%Y-%m-%d')
        return dt.strftime('%d-%m-%Y')
    except (ValueError, TypeError):
        return value

# ─── Authentication Routes ───────────────────────────────────────────

@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('index'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
        conn.close()
        if user and check_password_hash(user['password_hash'], password):
            session['user_id'] = user['id']
            session['username'] = user['username']
            return redirect(url_for('index'))
        else:
            flash('Invalid username or password.', 'danger')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'success')
    return redirect(url_for('login'))

@app.route('/change_password', methods=['GET', 'POST'])
@login_required
def change_password():
    if request.method == 'POST':
        current_password = request.form.get('current_password', '')
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')

        if not current_password or not new_password:
            flash('All fields are required.', 'danger')
            return render_template('change_password.html')

        if new_password != confirm_password:
            flash('New passwords do not match.', 'danger')
            return render_template('change_password.html')

        if len(new_password) < 4:
            flash('Password must be at least 4 characters.', 'danger')
            return render_template('change_password.html')

        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()

        if not check_password_hash(user['password_hash'], current_password):
            conn.close()
            flash('Current password is incorrect.', 'danger')
            return render_template('change_password.html')

        conn.execute(
            'UPDATE users SET password_hash = ? WHERE id = ?',
            (generate_password_hash(new_password), session['user_id'])
        )
        conn.commit()
        conn.close()
        flash('Password changed successfully.', 'success')
        return redirect(url_for('index'))

    return render_template('change_password.html')

# ─── Dashboard / Patient List ────────────────────────────────────────

@app.route('/')
@login_required
def index():
    conn = get_db_connection()
    search_query = request.args.get('search', '')
    
    if search_query:
        patients = conn.execute(
            """
            SELECT p.*,
                   (COALESCE((SELECT SUM(amount) FROM charges WHERE patient_id = p.id), 0.0) -
                    COALESCE((SELECT SUM(amount) FROM deposits WHERE patient_id = p.id), 0.0)) AS balance_due
            FROM patients p
            WHERE p.name LIKE ? OR p.phone LIKE ?
            ORDER BY p.id DESC
            """,
            ('%' + search_query + '%', '%' + search_query + '%')
        ).fetchall()
    else:
        patients = conn.execute(
            """
            SELECT p.*,
                   (COALESCE((SELECT SUM(amount) FROM charges WHERE patient_id = p.id), 0.0) -
                    COALESCE((SELECT SUM(amount) FROM deposits WHERE patient_id = p.id), 0.0)) AS balance_due
            FROM patients p
            ORDER BY p.id DESC
            """
        ).fetchall()
        
    # Calculate some basic metrics
    total_patients = conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
    active_patients = conn.execute("SELECT COUNT(*) FROM patients WHERE status='Admitted'").fetchone()[0]
    
    conn.close()
    return render_template('index.html', patients=patients, search_query=search_query, 
                           total_patients=total_patients, active_patients=active_patients)

# Add Patient
@app.route('/patient/add', methods=['GET', 'POST'])
@login_required
def add_patient():
    if request.method == 'POST':
        name = request.form['name']
        age = request.form['age']
        gender = request.form['gender']
        phone = request.form['phone']
        address = request.form['address']
        admitted_date = request.form['admitted_date']
        
        conn = get_db_connection()
        conn.execute('''
            INSERT INTO patients (name, age, gender, phone, address, status, admitted_date, discharge_date)
            VALUES (?, ?, ?, ?, ?, 'Admitted', ?, NULL)
        ''', (name, age, gender, phone, address, admitted_date))
        conn.commit()
        conn.close()
        flash('Patient registered successfully.', 'success')
        return redirect(url_for('index'))
        
    return render_template('patient_form.html', patient=None)

# Delete Patient
@app.route('/patient/delete/<int:id>', methods=['GET', 'POST'])
@login_required
def delete_patient(id):
    conn = get_db_connection()
    conn.execute("DELETE FROM patients WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash('Patient record removed.', 'success')
    return redirect(url_for('index'))

# Edit Patient
@app.route('/patient/edit/<int:id>', methods=['GET', 'POST'])
@login_required
def edit_patient(id):
    conn = get_db_connection()
    patient = conn.execute("SELECT * FROM patients WHERE id = ?", (id,)).fetchone()
    
    if request.method == 'POST':
        name = request.form['name']
        age = request.form['age']
        gender = request.form['gender']
        phone = request.form['phone']
        address = request.form['address']
        admitted_date = request.form['admitted_date']
        discharge_date = request.form.get('discharge_date') or None
        status = request.form['status']
        
        # Reset discharge date if active
        if status == 'Admitted':
            discharge_date = None
            
        conn.execute('''
            UPDATE patients 
            SET name=?, age=?, gender=?, phone=?, address=?, status=?, admitted_date=?, discharge_date=?
            WHERE id=?
        ''', (name, age, gender, phone, address, status, admitted_date, discharge_date, id))
        conn.commit()
        conn.close()
        flash('Patient details updated.', 'success')
        return redirect(url_for('index'))
        
    conn.close()
    return render_template('patient_form.html', patient=patient)

# Patient Billing Page
@app.route('/patient/<int:id>/billing', methods=['GET'])
@login_required
def billing(id):
    conn = get_db_connection()
    patient = conn.execute("SELECT * FROM patients WHERE id = ?", (id,)).fetchone()
    charges = conn.execute("SELECT * FROM charges WHERE patient_id = ? ORDER BY id DESC", (id,)).fetchall()
    deposits = conn.execute("SELECT * FROM deposits WHERE patient_id = ? ORDER BY id DESC", (id,)).fetchall()
    
    total_charges = sum(item['amount'] for item in charges)
    total_deposits = sum(item['amount'] for item in deposits)
    balance_due = total_charges - total_deposits
    
    conn.close()
    return render_template('billing.html', patient=patient, charges=charges, 
                           deposits=deposits, total_charges=total_charges, 
                           total_deposits=total_deposits, balance_due=balance_due)

# Add Charge
@app.route('/patient/<int:id>/charge/add', methods=['POST'])
@login_required
def add_charge(id):
    category = request.form['category']
    description = request.form['description']
    amount = float(request.form['amount'] or 0)
    date = request.form['date'] or datetime.now().strftime('%Y-%m-%d')
    
    conn = get_db_connection()
    conn.execute('''
        INSERT INTO charges (patient_id, category, description, amount, date)
        VALUES (?, ?, ?, ?, ?)
    ''', (id, category, description, amount, date))
    conn.commit()
    conn.close()
    flash('Charge added successfully.', 'success')
    return redirect(url_for('billing', id=id))

# Delete Charge
@app.route('/patient/<int:patient_id>/charge/delete/<int:charge_id>', methods=['POST'])
@login_required
def delete_charge(patient_id, charge_id):
    conn = get_db_connection()
    conn.execute("DELETE FROM charges WHERE id = ?", (charge_id,))
    conn.commit()
    conn.close()
    flash('Charge item removed.', 'success')
    return redirect(url_for('billing', id=patient_id))

# Add Deposit
@app.route('/patient/<int:id>/deposit/add', methods=['POST'])
@login_required
def add_deposit(id):
    amount = float(request.form['amount'] or 0)
    date = request.form['date'] or datetime.now().strftime('%Y-%m-%d')
    payment_mode = request.form['payment_mode']
    
    conn = get_db_connection()
    conn.execute('''
        INSERT INTO deposits (patient_id, amount, date, payment_mode)
        VALUES (?, ?, ?, ?)
    ''', (id, amount, date, payment_mode))
    conn.commit()
    conn.close()
    flash('Deposit registered successfully.', 'success')
    return redirect(url_for('billing', id=id))

# Delete Deposit
@app.route('/patient/<int:patient_id>/deposit/delete/<int:deposit_id>', methods=['POST'])
@login_required
def delete_deposit(patient_id, deposit_id):
    conn = get_db_connection()
    conn.execute("DELETE FROM deposits WHERE id = ?", (deposit_id,))
    conn.commit()
    conn.close()
    flash('Deposit transaction removed.', 'success')
    return redirect(url_for('billing', id=patient_id))

# Invoice / Final Bill View
@app.route('/patient/<int:id>/invoice')
@login_required
def invoice(id):
    conn = get_db_connection()
    patient = conn.execute("SELECT * FROM patients WHERE id = ?", (id,)).fetchone()
    charges = conn.execute("SELECT * FROM charges WHERE patient_id = ?", (id,)).fetchall()
    deposits = conn.execute("SELECT * FROM deposits WHERE patient_id = ?", (id,)).fetchall()
    
    # Calculate group totals for clean billing display , name after ==  should be exactly same as database category name (case sensitive)
    consulting_charges = sum(c['amount'] for c in charges if c['category'] == 'Consulting Charge')
    room_charges = sum(c['amount'] for c in charges if c['category'] == 'Room Charge')
    doctor_visit_charges = sum(c['amount'] for c in charges if c['category'] == 'Doctor visit Charge')
    nursing_charges = sum(c['amount'] for c in charges if c['category'] == 'Nursing Charge')
    icu_charges = sum(c['amount'] for c in charges if c['category'] == 'ICU Charge')
    ecg_charges = sum(c['amount'] for c in charges if c['category'] == 'ECG Charge')
    other_charges = sum(c['amount'] for c in charges if c['category'] == 'Other Miscellaneous')


    total_charges = sum(item['amount'] for item in charges)
    total_deposits = sum(item['amount'] for item in deposits)
    balance_due = total_charges - total_deposits
    
    conn.close()
    return render_template('invoice.html', patient=patient, charges=charges, deposits=deposits,
                           room_charges=room_charges, nursing_charges=nursing_charges,
                           icu_charges=icu_charges, ecg_charges=ecg_charges, consulting_charges=consulting_charges,
                           doctor_visit_charges=doctor_visit_charges, other_charges=other_charges,
                           total_charges=total_charges, total_deposits=total_deposits, balance_due=balance_due)




# Index Page
@app.route('/patient/<int:id>/bal', methods=['GET'])
@login_required
def bal(id):
    conn = get_db_connection()
    patient = conn.execute("SELECT * FROM patients WHERE id = ?", (id,)).fetchone()
    charges = conn.execute("SELECT * FROM charges WHERE patient_id = ? ORDER BY id DESC", (id,)).fetchall()
    deposits = conn.execute("SELECT * FROM deposits WHERE patient_id = ? ORDER BY id DESC", (id,)).fetchall()
    
    total_charges = sum(item['amount'] for item in charges)
    total_deposits = sum(item['amount'] for item in deposits)
    balance_due = total_charges - total_deposits
    
    conn.close()
    return render_template('index.html', patient=patient, charges=charges, 
                           deposits=deposits, total_charges=total_charges, 
                           total_deposits=total_deposits, balance_due=balance_due)





def open_browser():
    webbrowser.open_new('http://127.0.0.1:5000/login')

if __name__ == '__main__':

    init_db()
    # Opens browser shortly after server startup
    Timer(1, open_browser).start()
    app.run(port=5000, debug=True)
    