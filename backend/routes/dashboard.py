from flask import Blueprint, jsonify, request
from functools import wraps
import jwt
from jwt import ExpiredSignatureError, InvalidTokenError
from extensions import mysql
from flask import current_app

dashboard_bp = Blueprint('dashboard', __name__)

def verify_jwt(token):
    try:
        payload = jwt.decode(token, current_app.config['SECRET_KEY'], algorithms=['HS256'])
        return payload
    except ExpiredSignatureError:
        return None
    except InvalidTokenError:
        return None

def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get('Authorization', None)
        if not auth_header or not auth_header.startswith('Bearer '):
            return jsonify({'error': 'Authorization token is missing'}), 401
        token = auth_header.split(' ')[1]
        payload = verify_jwt(token)
        if not payload:
            return jsonify({'error': 'Invalid or expired token'}), 401
        kwargs['user_id'] = payload.get('user_id')
        kwargs['role'] = payload.get('role')
        return f(*args, **kwargs)
    return decorated

@dashboard_bp.route('/summary', methods=['GET'])
@token_required
def get_summary(user_id=None, role=None):
    if not user_id:
        return jsonify({'error': 'User ID not found in token'}), 401

    cur = mysql.connection.cursor()

    # Mengambil total pengeluaran
    cur.execute("""
        SELECT IFNULL(SUM(realisasi), 0) AS total_pengeluaran
        FROM pengeluaran
        WHERE created_by = %s
        AND bulan = MONTH(CURRENT_DATE())
        AND tahun = YEAR(CURRENT_DATE())
    """, (user_id,))
    pengeluaran = cur.fetchone()
    pengeluaran_total = float(pengeluaran['total_pengeluaran']) if pengeluaran else 0.0

    # Mengambil total pemasukan
    cur.execute("""
        SELECT IFNULL(SUM(jumlah), 0) AS total_pemasukan
        FROM pemasukan
        WHERE user_id = %s
        AND MONTH(tanggal) = MONTH(CURRENT_DATE())
        AND YEAR(tanggal) = YEAR(CURRENT_DATE())
    """, (user_id,))
    pemasukan = cur.fetchone()
    pemasukan_total = float(pemasukan['total_pemasukan']) if pemasukan else 0.0

    # Mengambil laporan yang sudah dan belum ditandatangani
    cur.execute("""
        SELECT
            SUM(CASE WHEN status_tandatangan = TRUE THEN 1 ELSE 0 END) AS sudah,
            SUM(CASE WHEN status_tandatangan = FALSE THEN 1 ELSE 0 END) AS belum
        FROM reports
        WHERE user_id = %s
    """, (user_id,))
    tanda = cur.fetchone()

    cur.close()

    return jsonify({
        'total_pemasukan': pemasukan_total,
        'total_pengeluaran': pengeluaran_total,
        'laporan_sudah_tandatangan': tanda['sudah'],
        'laporan_belum_tandatangan': tanda['belum'],
        'role': role
    })


@dashboard_bp.route('/graph/pemasukan-vs-pengeluaran', methods=['GET'])
@token_required
def graph_pemasukan_vs_pengeluaran(user_id=None, role=None):
    periode = request.args.get('periode', 'bulan')
    cur = mysql.connection.cursor()

    if periode == 'bulan':
        cur.execute("""
            SELECT bulan, 0 AS pemasukan, SUM(realisasi) AS pengeluaran
            FROM pengeluaran
            WHERE created_by = %s
            GROUP BY bulan
            ORDER BY bulan
        """, (user_id,))
    else:
        cur.execute("""
            SELECT tahun, 0 AS pemasukan, SUM(realisasi) AS pengeluaran
            FROM pengeluaran
            WHERE created_by = %s
            GROUP BY tahun
            ORDER BY tahun
        """, (user_id,))

    rows = cur.fetchall()
    cur.close()

    data = []
    for row in rows:
        data.append({
            'bulan' if 'bulan' in row else 'tahun': row.get('bulan') or row.get('tahun'),
            'pemasukan': float(row['pemasukan']),
            'pengeluaran': float(row['pengeluaran'])
        })
    return jsonify(data)

@dashboard_bp.route('/graph/pengeluaran-per-divisi', methods=['GET'])
@token_required
def graph_pengeluaran_per_divisi(user_id=None, role=None):
    periode = request.args.get('periode', 'bulan')
    cur = mysql.connection.cursor()

    if periode == 'bulan':
        cur.execute("""
            SELECT divisi, SUM(realisasi) AS total_pengeluaran
            FROM pengeluaran
            INNER JOIN divisi ON pengeluaran.divisi_id = divisi.id
            WHERE created_by = %s
              AND bulan = MONTH(CURRENT_DATE())
              AND tahun = YEAR(CURRENT_DATE())
            GROUP BY divisi
        """, (user_id,))
    else:
        cur.execute("""
            SELECT divisi.nama, SUM(pengeluaran.realisasi) AS total_pengeluaran
            FROM pengeluaran
            INNER JOIN divisi ON pengeluaran.divisi_id = divisi.id
            WHERE pengeluaran.created_by = %s
            AND pengeluaran.bulan = MONTH(CURRENT_DATE())
            AND pengeluaran.tahun = YEAR(CURRENT_DATE())
            GROUP BY divisi.nama
        """, (user_id,))

    rows = cur.fetchall()
    cur.close()
    return jsonify([{
        'divisi': row['divisi'],
        'total_pengeluaran': float(row['total_pengeluaran'])
    } for row in rows])

@dashboard_bp.route('/add-pemasukan', methods=['POST'])
@token_required
def add_pemasukan(user_id=None, role=None):
    data = request.get_json()  # Ambil data JSON dari request
    nominal = data.get('nominal')  # Ambil nominal dari data yang dikirim
    deskripsi = data.get('deskripsi', '')  # Ambil deskripsi (default kosong jika tidak ada)

    # Validasi data
    if nominal is None:
        return jsonify({'error': 'Nominal harus diisi'}), 400
    if role not in ['pegawai', 'manajer']:
        return jsonify({'error': 'Role tidak diizinkan input pemasukan'}), 403

    cur = mysql.connection.cursor()
    try:
        cur.execute("""
            INSERT INTO pemasukan (user_id, jumlah, deskripsi, tanggal)
            VALUES (%s, %s, %s, CURDATE())
        """, (user_id, nominal, deskripsi))
        mysql.connection.commit()
    except Exception as e:
        cur.close()
        return jsonify({'error': str(e)}), 500  # Jika error

    cur.close()
    return jsonify({'message': 'Pemasukan berhasil disimpan'}), 201  # Respons sukses

@dashboard_bp.route('/user', methods=['GET'])
@token_required
def get_user(user_id=None, role=None):
    cur = mysql.connection.cursor()
    cur.execute("SELECT full_name, role FROM users WHERE id = %s", (user_id,))
    row = cur.fetchone()
    cur.close()

    if not row:
        return jsonify({'full_name': 'User', 'role': role})
    return jsonify({'full_name': row['full_name'], 'role': row['role']})

@dashboard_bp.route('/notifications', methods=['GET'])
@token_required
def get_notifications(user_id=None, role=None):
    cur = mysql.connection.cursor()

    cur.execute("""
        SELECT IFNULL(SUM(realisasi), 0) AS total_pengeluaran
        FROM pengeluaran
        WHERE created_by = %s
        AND bulan = MONTH(CURRENT_DATE())
        AND tahun = YEAR(CURRENT_DATE())
    """, (user_id,))
    total_pengeluaran = cur.fetchone()['total_pengeluaran']

    cur.execute("""
        SELECT IFNULL(SUM(jumlah), 0) AS total_pemasukan
        FROM pemasukan
        WHERE user_id = %s
        AND MONTH(tanggal) = MONTH(CURRENT_DATE())
        AND YEAR(tanggal) = YEAR(CURRENT_DATE())
    """, (user_id,))
    total_pemasukan = cur.fetchone()['total_pemasukan']

    cur.execute("""
        SELECT IFNULL(SUM(realisasi), 0) AS total_pengeluaran_bulan_lalu
        FROM pengeluaran
        WHERE created_by = %s
        AND (
            (bulan = MONTH(CURRENT_DATE()) - 1 AND tahun = YEAR(CURRENT_DATE()))
            OR (MONTH(CURRENT_DATE()) = 1 AND bulan = 12 AND tahun = YEAR(CURRENT_DATE()) - 1)
        )
    """, (user_id,))
    pengeluaran_lalu = cur.fetchone()['total_pengeluaran_bulan_lalu']

    cur.execute("""
        SELECT
            SUM(CASE WHEN status_tandatangan = TRUE THEN 1 ELSE 0 END) AS sudah,
            SUM(CASE WHEN status_tandatangan = FALSE THEN 1 ELSE 0 END) AS belum
        FROM reports
        WHERE user_id = %s
    """, (user_id,))
    tanda = cur.fetchone()
    cur.close()

    notifications = []

    if total_pengeluaran > total_pemasukan:
        notifications.append({'type': 'warning', 'message': 'Pengeluaran bulan ini melebihi pemasukan.'})
    if total_pengeluaran > pengeluaran_lalu:
        notifications.append({'type': 'warning', 'message': 'Pengeluaran bulan ini lebih besar dari bulan sebelumnya.'})
    if total_pengeluaran > 0.8 * total_pemasukan:
        notifications.append({'type': 'info', 'message': 'Pengeluaran bulan ini mendekati pemasukan.'})
    if tanda['sudah'] > 0:
        notifications.append({'type': 'success', 'message': f'Ada {tanda["sudah"]} laporan yang sudah ditandatangani.'})
    if tanda['belum'] > 0:
        notifications.append({'type': 'info', 'message': f'Ada {tanda["belum"]} laporan yang belum ditandatangani. Segera lengkapi dan kirim.'})

    return jsonify(notifications)

@dashboard_bp.route('/total_pengeluaran', methods=['GET'])
def total_pengeluaran():
    try:
        cur = mysql.connection.cursor()
        cur.execute("SELECT SUM(realisasi) AS total FROM pengeluaran")
        result = cur.fetchone()
        cur.close()
        return jsonify({'total_pengeluaran': result['total'] or 0})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
