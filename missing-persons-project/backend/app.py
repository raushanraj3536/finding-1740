"""
Finding Missing Persons Using AI — Backend API
Department of Computer Science & Engineering
Motihari College of Engineering
"""

from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta
import os, uuid, json, traceback, smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders

app = Flask(__name__)
CORS(app)

BASE_DIR      = os.path.abspath(os.path.dirname(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

app.config['SQLALCHEMY_DATABASE_URI']        = f'sqlite:///{os.path.join(BASE_DIR, "missing_persons.db")}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER']                  = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH']             = 16 * 1024 * 1024

# ──────────────────────────────────────────────────────────────────────────────
# EMAIL SETTINGS
# Get Gmail App Password: myaccount.google.com → Security → App Passwords
# ──────────────────────────────────────────────────────────────────────────────
EMAIL_SENDER    = "rajr00086@gmail.com"    # <-- change this
EMAIL_PASSWORD  = "mflrxsfmqlehrhhw"  # <-- change this (16-char App Password)
EMAIL_SMTP_HOST = "smtp.gmail.com"
EMAIL_SMTP_PORT = 587

# ──────────────────────────────────────────────────────────────────────────────
# ANTI-SPAM COOLDOWN
# Minimum minutes between repeat emails for the SAME person.
# e.g. 30 = email sent at most once every 30 minutes per person.
# ──────────────────────────────────────────────────────────────────────────────
EMAIL_COOLDOWN_MINUTES = 30

db = SQLAlchemy(app)
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg'}


@app.errorhandler(Exception)
def handle_exception(e):
    traceback.print_exc()
    return jsonify({'error': str(e), 'results': [], 'total': 0}), 500


# ─── Models ───────────────────────────────────────────────────────────────────
class MissingPerson(db.Model):
    id                 = db.Column(db.String(36),  primary_key=True, default=lambda: str(uuid.uuid4()))
    name               = db.Column(db.String(100), nullable=False)
    age                = db.Column(db.Integer,     nullable=False)
    gender             = db.Column(db.String(10),  nullable=False)
    last_seen_location = db.Column(db.String(200), nullable=False)
    last_seen_date     = db.Column(db.String(20),  nullable=False)
    description        = db.Column(db.Text,        nullable=True)
    contact_name       = db.Column(db.String(100), nullable=False)
    contact_phone      = db.Column(db.String(15),  nullable=False)
    contact_email      = db.Column(db.String(120), nullable=True)
    photo_path         = db.Column(db.String(300), nullable=True)
    face_encoding      = db.Column(db.Text,        nullable=True)
    status             = db.Column(db.String(20),  default='missing')
    reported_at        = db.Column(db.DateTime,    default=datetime.utcnow)
    found_at           = db.Column(db.DateTime,    nullable=True)
    case_number        = db.Column(db.String(20),  unique=True, nullable=False)
    email_notified     = db.Column(db.Boolean,     default=False)
    last_email_sent_at = db.Column(db.DateTime,    nullable=True)   # NEW: cooldown tracking

    def to_dict(self):
        try:
            notified = bool(self.email_notified)
        except Exception:
            notified = False
        return {
            'id': self.id, 'name': self.name, 'age': self.age, 'gender': self.gender,
            'last_seen_location': self.last_seen_location, 'last_seen_date': self.last_seen_date,
            'description': self.description, 'contact_name': self.contact_name,
            'contact_phone': self.contact_phone, 'contact_email': self.contact_email,
            'photo_url': f'/api/photo/{self.id}' if self.photo_path else None,
            'status': self.status,
            'reported_at': self.reported_at.isoformat() if self.reported_at else None,
            'found_at': self.found_at.isoformat() if self.found_at else None,
            'case_number': self.case_number, 'email_notified': notified,
            'last_email_sent_at': self.last_email_sent_at.isoformat() if self.last_email_sent_at else None,
        }


class SearchLog(db.Model):
    id                   = db.Column(db.Integer,    primary_key=True)
    searched_at          = db.Column(db.DateTime,   default=datetime.utcnow)
    result_count         = db.Column(db.Integer,    default=0)
    top_match_id         = db.Column(db.String(36), nullable=True)
    top_match_confidence = db.Column(db.Float,      nullable=True)


class EmailNotificationLog(db.Model):
    id              = db.Column(db.Integer,     primary_key=True)
    person_id       = db.Column(db.String(36),  nullable=False)
    recipient_email = db.Column(db.String(120), nullable=False)
    sent_at         = db.Column(db.DateTime,    default=datetime.utcnow)
    confidence      = db.Column(db.Float,       nullable=True)
    search_location = db.Column(db.String(200), nullable=True)
    latitude        = db.Column(db.Float,       nullable=True)   # NEW: GPS
    longitude       = db.Column(db.Float,       nullable=True)   # NEW: GPS
    success         = db.Column(db.Boolean,     default=False)
    error_message   = db.Column(db.Text,        nullable=True)


# ─── Helpers ──────────────────────────────────────────────────────────────────
def allowed_file(filename):
    if not filename:
        return True  # webcam blobs arrive with no filename
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def generate_case_number():
    today = datetime.utcnow()
    try:
        from sqlalchemy import text as sa_text
        count = db.session.execute(
            sa_text("SELECT COUNT(*) FROM missing_person WHERE strftime('%Y', reported_at) = :yr"),
            {'yr': str(today.year)}
        ).scalar() or 0
    except Exception:
        count = 0
    return f"MCE-MP-{today.year}-{str(count + 1).zfill(4)}"


def get_face_encoding(image_path):
    try:
        import face_recognition
        image = face_recognition.load_image_file(image_path)
        encodings = face_recognition.face_encodings(image)
        if encodings:
            return encodings[0].tolist()
    except ImportError:
        pass
    except Exception as ex:
        print(f"[get_face_encoding] {ex}")
    return []


def compare_faces(known_encoding_json, unknown_image_path):
    try:
        import face_recognition
        import numpy as np
        known    = np.array(json.loads(known_encoding_json))
        img      = face_recognition.load_image_file(unknown_image_path)
        unknowns = face_recognition.face_encodings(img)
        if not unknowns:
            return False, 0.0
        distance   = face_recognition.face_distance([known], unknowns[0])[0]
        confidence = round(max(0.0, min(100.0, (1 - distance) * 100)), 2)
        matched    = bool(distance < 0.6)
        print(f"[compare_faces] distance={distance:.3f}  confidence={confidence}%  matched={matched}")
        return matched, confidence
    except ImportError:
        print("[compare_faces] face_recognition not installed")
        return False, 0.0
    except Exception as ex:
        print(f"[compare_faces] ERROR: {ex}")
        traceback.print_exc()
        return False, 0.0


def is_on_cooldown(person):
    """
    Returns True if an email was sent for this person within EMAIL_COOLDOWN_MINUTES.
    Prevents spam when camera scans every 2-3 seconds.
    """
    if not person.last_email_sent_at:
        return False
    elapsed = datetime.utcnow() - person.last_email_sent_at
    on_cooldown = elapsed < timedelta(minutes=EMAIL_COOLDOWN_MINUTES)
    if on_cooldown:
        remaining = int((timedelta(minutes=EMAIL_COOLDOWN_MINUTES) - elapsed).total_seconds() / 60)
        print(f"[email] Cooldown active for {person.name} — {remaining} min remaining")
    return on_cooldown


# ─── Email ────────────────────────────────────────────────────────────────────
def send_match_notification(person, confidence, detection_location=None, latitude=None, longitude=None):
    """
    Send HTML alert email with GPS coordinates and Google Maps link.
    Returns (success: bool, error: str|None).
    """
    if not person.contact_email:
        return False, "No email registered for this case"
    if EMAIL_SENDER.strip() == "your_email@gmail.com" or EMAIL_PASSWORD.strip() == "your_app_password_here":
        print("[email] Skipping — credentials not configured in app.py")
        return False, "Email credentials not configured. Edit EMAIL_SENDER and EMAIL_PASSWORD in app.py."

    try:
        detection_time = datetime.utcnow().strftime("%d %B %Y at %H:%M UTC")
        ist_offset     = timedelta(hours=5, minutes=30)
        detection_ist  = (datetime.utcnow() + ist_offset).strftime("%d %B %Y at %H:%M IST")

        # Build GPS / Maps block
        has_gps      = latitude is not None and longitude is not None
        maps_url     = f"https://www.google.com/maps?q={latitude},{longitude}" if has_gps else None
        maps_static  = f"https://maps.googleapis.com/maps/api/staticmap?center={latitude},{longitude}&zoom=15&size=560x220&markers=color:red%7C{latitude},{longitude}" if has_gps else None

        if has_gps:
            gps_html = f"""
<div style="margin:18px 0;border-radius:10px;overflow:hidden;border:2px solid #1a237e">
  <div style="background:#1a237e;color:#fff;padding:10px 16px;font-weight:700;font-size:.9rem;letter-spacing:1px">
    &#128205; DETECTION LOCATION (GPS)
  </div>
  <div style="padding:14px 16px;background:#f8f9ff">
    <table style="width:100%;border-collapse:collapse">
      <tr>
        <td style="padding:6px 0;font-weight:700;color:#1a237e;width:42%;font-size:.87rem">Latitude</td>
        <td style="padding:6px 0;font-size:.87rem">{latitude:.6f}&#176; N</td>
      </tr>
      <tr>
        <td style="padding:6px 0;font-weight:700;color:#1a237e;font-size:.87rem">Longitude</td>
        <td style="padding:6px 0;font-size:.87rem">{longitude:.6f}&#176; E</td>
      </tr>
      {"<tr><td style='padding:6px 0;font-weight:700;color:#1a237e;font-size:.87rem'>Address</td><td style='padding:6px 0;font-size:.87rem'>" + detection_location + "</td></tr>" if detection_location else ""}
    </table>
    <div style="margin-top:12px;text-align:center">
      <a href="{maps_url}" style="display:inline-block;background:linear-gradient(135deg,#1a237e,#0d47a1);color:#fff;padding:10px 24px;border-radius:8px;font-weight:700;text-decoration:none;font-size:.88rem">
        &#127758; Open in Google Maps
      </a>
    </div>
  </div>
</div>"""
            gps_plain = f"\nGPS COORDINATES:\n  Latitude : {latitude:.6f}\n  Longitude: {longitude:.6f}\n  Maps Link: {maps_url}\n"
        else:
            loc_text  = detection_location or "Not available"
            gps_html  = f'<p style="color:#555;font-size:.87rem"><b>Detection Location:</b> {loc_text}</p>'
            gps_plain = f"\nDetection Location: {loc_text}\n"

        msg = MIMEMultipart('mixed')
        msg['Subject'] = f"\U0001F6A8 ALERT: Potential Match — {person.name} | {person.case_number}"
        msg['From']    = f"FindHope AI <{EMAIL_SENDER}>"
        msg['To']      = person.contact_email

        html_body = f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"/><style>
body{{font-family:Arial,sans-serif;background:#f0f2f5;margin:0;padding:0}}
.wrap{{max-width:600px;margin:24px auto;background:#fff;border-radius:14px;overflow:hidden;box-shadow:0 6px 30px rgba(0,0,0,.13)}}
.hdr{{background:linear-gradient(135deg,#1a237e 0%,#0d47a1 100%);color:#fff;padding:32px 28px;text-align:center}}
.hdr .logo{{font-size:2.6rem;margin-bottom:6px}}
.hdr h2{{margin:0;font-size:1.45rem;letter-spacing:1px;font-weight:800}}
.hdr p{{margin:5px 0 0;color:#c5cae9;font-size:.83rem;letter-spacing:.5px}}
.alert-bar{{background:linear-gradient(90deg,#b71c1c,#c62828);color:#fff;padding:13px 20px;text-align:center;font-weight:800;font-size:.95rem;letter-spacing:2px}}
.body{{padding:26px 28px}}
.conf-box{{background:linear-gradient(135deg,#e8f5e9,#f1f8e9);border:2px solid #43a047;border-radius:12px;padding:18px;text-align:center;margin:18px 0}}
.conf-box .pct{{font-size:3.2rem;font-weight:900;color:#1b5e20;line-height:1}}
.conf-box .sub{{margin:6px 0 0;color:#388e3c;font-size:.82rem;letter-spacing:1px;text-transform:uppercase}}
.section-hdr{{background:#e8eaf6;color:#1a237e;font-weight:700;font-size:.8rem;letter-spacing:2px;text-transform:uppercase;padding:8px 14px;border-radius:6px;margin:18px 0 8px}}
table.info{{width:100%;border-collapse:collapse}}
table.info td{{padding:9px 12px;border-bottom:1px solid #f0f0f0;font-size:.87rem;color:#333}}
table.info td:first-child{{font-weight:700;color:#1a237e;width:42%}}
.warn{{background:#fff8e1;border-left:4px solid #f9a825;padding:13px 16px;border-radius:0 8px 8px 0;font-size:.82rem;color:#5d4037;margin-top:18px;line-height:1.6}}
.cta{{text-align:center;margin:22px 0 8px}}
.cta a{{display:inline-block;background:linear-gradient(135deg,#1a237e,#0d47a1);color:#fff;padding:13px 32px;border-radius:30px;font-weight:800;text-decoration:none;font-size:.93rem;letter-spacing:.5px;box-shadow:0 4px 14px rgba(26,35,126,.35)}}
.foot{{background:#f4f6fb;padding:16px 26px;text-align:center;font-size:.72rem;color:#607d8b;border-top:1px solid #e8eaf6;line-height:1.8}}
.foot b{{color:#1a237e}}
.badge{{display:inline-block;background:#e8eaf6;color:#3949ab;padding:2px 10px;border-radius:20px;font-size:.7rem;font-weight:700;margin:2px}}
</style></head>
<body>
<div class="wrap">
  <div class="hdr">
    <div class="logo">&#128269;</div>
    <h2>FindHope AI System</h2>
    <p>Motihari College of Engineering &nbsp;&bull;&nbsp; CSE Department</p>
  </div>

  <div class="alert-bar">&#128680;&nbsp; POTENTIAL FACE MATCH DETECTED</div>

  <div class="body">
    <p style="font-size:.93rem">Dear <b>{person.contact_name}</b>,</p>
    <p style="font-size:.88rem;color:#444;line-height:1.7">Our AI facial recognition system has detected a <b>potential match</b> for the missing person you registered. Please review this alert immediately and verify in person.</p>

    <div class="conf-box">
      <div class="pct">{confidence}%</div>
      <div class="sub">AI Face Match Confidence Score</div>
    </div>

    <div class="section-hdr">&#128100; Missing Person Details</div>
    <table class="info">
      <tr><td>Missing Person</td><td><b>{person.name}</b></td></tr>
      <tr><td>Case Number</td><td><b style="color:#1a237e">{person.case_number}</b></td></tr>
      <tr><td>Age &amp; Gender</td><td>{person.age} years &nbsp;|&nbsp; {person.gender}</td></tr>
      <tr><td>Last Seen Location</td><td>{person.last_seen_location}</td></tr>
      <tr><td>Last Seen Date</td><td>{person.last_seen_date}</td></tr>
      <tr><td>Description</td><td>{person.description or '—'}</td></tr>
    </table>

    <div class="section-hdr">&#128222; Contact Information</div>
    <table class="info">
      <tr><td>Contact Person</td><td>{person.contact_name}</td></tr>
      <tr><td>Phone Number</td><td><b>{person.contact_phone}</b></td></tr>
      <tr><td>Alert Email</td><td>{person.contact_email}</td></tr>
    </table>

    <div class="section-hdr">&#128336; Detection Details</div>
    <table class="info">
      <tr><td>Detection Time (UTC)</td><td>{detection_time}</td></tr>
      <tr><td>Detection Time (IST)</td><td>{detection_ist}</td></tr>
    </table>

    {gps_html}

    <div class="warn">
      <b>&#9888;&#65039; Important Notice:</b> This is an AI-generated alert with <b>{confidence}%</b> confidence.
      AI systems are not 100% accurate. Please <b>verify the match in person</b> before taking any action.
      If you believe this is genuine, contact local police or dial <b>112</b> immediately.
    </div>

    <div class="cta">
      <a href="http://127.0.0.1:5000">&#128269; View Full Case Details &rarr;</a>
    </div>
  </div>

  <div class="foot">
    <p>This is an automated alert from <b>FindHope Missing Persons AI System</b>.</p>
    <p>
      <span class="badge">Case {person.case_number}</span>
      <span class="badge">Dept. of CSE</span>
      <span class="badge">MCE Motihari, Bihar</span>
    </p>
    <p style="margin-top:8px;color:#90a4ae">If this is not your case, please ignore this email.</p>
  </div>
</div>
</body></html>"""

        plain_body = (
            f"FindHope AI Alert — Potential Match Found\n"
            f"==========================================\n"
            f"Missing Person : {person.name}\n"
            f"Case Number    : {person.case_number}\n"
            f"Confidence     : {confidence}%\n"
            f"Detection (UTC): {detection_time}\n"
            f"Detection (IST): {detection_ist}\n"
            f"Age / Gender   : {person.age} | {person.gender}\n"
            f"Last Seen      : {person.last_seen_location}\n"
            f"Last Seen Date : {person.last_seen_date}\n"
            f"Contact Phone  : {person.contact_phone}\n"
            f"{gps_plain}\n"
            f"IMPORTANT: Please verify in person. Contact police (112) if genuine.\n"
            f"-- FindHope AI System | MCE Motihari, Bihar"
        )

        alt_part = MIMEMultipart('alternative')
        alt_part.attach(MIMEText(plain_body, 'plain'))
        alt_part.attach(MIMEText(html_body, 'html'))
        msg.attach(alt_part)

        # Attach registered photo
        if person.photo_path and os.path.exists(person.photo_path):
            with open(person.photo_path, 'rb') as f:
                part = MIMEBase('application', 'octet-stream')
                part.set_payload(f.read())
            encoders.encode_base64(part)
            part.add_header('Content-Disposition',
                            f'attachment; filename="registered_photo_{person.case_number}.jpg"')
            msg.attach(part)

        print(f"[email] Sending to {person.contact_email} ...")
        with smtplib.SMTP(EMAIL_SMTP_HOST, EMAIL_SMTP_PORT, timeout=15) as server:
            server.ehlo(); server.starttls(); server.ehlo()
            server.login(EMAIL_SENDER, EMAIL_PASSWORD)
            server.sendmail(EMAIL_SENDER, person.contact_email, msg.as_string())
        print(f"[email] ✅ Sent to {person.contact_email}")
        return True, None

    except smtplib.SMTPAuthenticationError as e:
        err = f"Gmail auth failed — use App Password not login password. ({e})"
        print(f"[email] ❌ {err}")
        return False, err
    except smtplib.SMTPException as e:
        err = f"SMTP error: {e}"
        print(f"[email] ❌ {err}")
        return False, err
    except Exception as e:
        err = f"Email error: {e}"
        print(f"[email] ❌ {err}")
        traceback.print_exc()
        return False, err


def log_email(person_id, recipient, confidence, success, error_msg, location=None, lat=None, lng=None):
    try:
        db.session.add(EmailNotificationLog(
            person_id=person_id, recipient_email=recipient,
            confidence=confidence, search_location=location,
            latitude=lat, longitude=lng,
            success=success, error_message=error_msg
        ))
        db.session.commit()
    except Exception as e:
        print(f"[log_email] {e}")
        db.session.rollback()


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route('/api/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok', 'timestamp': datetime.utcnow().isoformat()})


@app.route('/api/debug', methods=['GET'])
def debug_info():
    try:
        import face_recognition
        fr_installed = True
        fr_version   = getattr(face_recognition, '__version__', 'installed')
    except ImportError:
        fr_installed = False
        fr_version   = "NOT INSTALLED — run: pip install face_recognition"

    total_persons    = MissingPerson.query.count()
    missing_persons  = MissingPerson.query.filter_by(status='missing').count()
    persons_with_enc = MissingPerson.query.filter(MissingPerson.face_encoding.isnot(None)).count()
    email_configured = not (EMAIL_SENDER.startswith("your_email") or EMAIL_PASSWORD.startswith("your_app"))

    return jsonify({
        'face_recognition_installed': fr_installed,
        'face_recognition_version':   fr_version,
        'email_configured':           email_configured,
        'email_sender':               EMAIL_SENDER if email_configured else "NOT SET",
        'email_cooldown_minutes':     EMAIL_COOLDOWN_MINUTES,
        'total_persons_in_db':        total_persons,
        'missing_persons':            missing_persons,
        'persons_with_face_encoding': persons_with_enc,
    })


@app.route('/api/report', methods=['POST'])
def report_missing_person():
    name               = request.form.get('name', '').strip()
    age                = request.form.get('age', 0)
    gender             = request.form.get('gender', '').strip()
    last_seen_location = request.form.get('last_seen_location', '').strip()
    last_seen_date     = request.form.get('last_seen_date', '').strip()
    description        = request.form.get('description', '').strip()
    contact_name       = request.form.get('contact_name', '').strip()
    contact_phone      = request.form.get('contact_phone', '').strip()
    contact_email      = request.form.get('contact_email', '').strip()

    if not all([name, age, gender, last_seen_location, last_seen_date, contact_name, contact_phone]):
        return jsonify({'error': 'Missing required fields'}), 400

    person_id     = str(uuid.uuid4())
    photo_path    = None
    face_encoding = None

    if 'photo' in request.files:
        photo = request.files['photo']
        if photo and allowed_file(photo.filename):
            photo_path = os.path.join(UPLOAD_FOLDER, secure_filename(f"{person_id}.jpg"))
            photo.save(photo_path)
            enc = get_face_encoding(photo_path)
            if enc:
                face_encoding = json.dumps(enc)
                print(f"[report] Face encoding stored for {name}")
            else:
                print(f"[report] No face detected in photo for {name}")

    person = MissingPerson(
        id=person_id, name=name, age=int(age), gender=gender,
        last_seen_location=last_seen_location, last_seen_date=last_seen_date,
        description=description, contact_name=contact_name,
        contact_phone=contact_phone, contact_email=contact_email,
        photo_path=photo_path, face_encoding=face_encoding,
        case_number=generate_case_number()
    )
    db.session.add(person)
    db.session.commit()
    print(f"[report] Saved {person.case_number} for {name}")
    return jsonify({
        'message': 'Reported successfully',
        'case_number': person.case_number,
        'id': person.id
    }), 201


@app.route('/api/search/face', methods=['POST'])
def search_by_face():
    """Face search used by both upload and live camera scan."""
    if 'photo' not in request.files:
        return jsonify({'error': 'No photo provided', 'results': [], 'total': 0}), 400

    photo              = request.files['photo']
    detection_location = request.form.get('location', None)

    # GPS coordinates sent from browser
    try:
        latitude  = float(request.form.get('latitude', ''))
    except (ValueError, TypeError):
        latitude = None
    try:
        longitude = float(request.form.get('longitude', ''))
    except (ValueError, TypeError):
        longitude = None

    temp_path = os.path.join(UPLOAD_FOLDER, f"search_{uuid.uuid4()}.jpg")
    try:
        photo.save(temp_path)
    except Exception as e:
        return jsonify({'error': f'Could not save photo: {e}', 'results': [], 'total': 0}), 500

    results     = []
    emails_sent = []

    try:
        persons = MissingPerson.query.filter_by(status='missing').filter(
            MissingPerson.face_encoding.isnot(None)
        ).all()
        print(f"[search/face] Checking {len(persons)} person(s) | GPS: {latitude},{longitude}")

        for person in persons:
            try:
                matched, confidence = compare_faces(person.face_encoding, temp_path)

                if matched or confidence > 30:
                    d = person.to_dict()
                    d['confidence'] = confidence
                    d['matched']    = matched
                    results.append(d)

                    # ── EMAIL with anti-spam cooldown ─────────────────────────
                    if matched and confidence >= 50 and person.contact_email:
                        if is_on_cooldown(person):
                            print(f"[email] Skipping {person.name} — cooldown active")
                        else:
                            print(f"[email] Sending alert for {person.name} ({confidence}%)")
                            ok, err = send_match_notification(
                                person, confidence,
                                detection_location=detection_location,
                                latitude=latitude,
                                longitude=longitude
                            )
                            log_email(
                                person.id, person.contact_email, confidence,
                                ok, err, detection_location, latitude, longitude
                            )
                            if ok:
                                try:
                                    person.email_notified     = True
                                    person.last_email_sent_at = datetime.utcnow()
                                    db.session.commit()
                                except Exception:
                                    db.session.rollback()
                                emails_sent.append({
                                    'person_id':  person.id,
                                    'email':      person.contact_email,
                                    'name':       person.name,
                                    'confidence': confidence
                                })
                            else:
                                print(f"[email] Failed: {err}")

            except Exception as ex:
                print(f"[search/face] Error on person {person.id}: {ex}")
                traceback.print_exc()
                continue

    except Exception as qe:
        try: os.remove(temp_path)
        except: pass
        print(f"[search/face] Query error: {qe}")
        traceback.print_exc()
        return jsonify({'error': str(qe), 'results': [], 'total': 0}), 500

    try: os.remove(temp_path)
    except: pass

    results.sort(key=lambda x: x['confidence'], reverse=True)

    try:
        sl = SearchLog(result_count=len(results))
        if results:
            sl.top_match_id         = results[0]['id']
            sl.top_match_confidence = results[0]['confidence']
        db.session.add(sl)
        db.session.commit()
    except Exception:
        db.session.rollback()

    print(f"[search/face] Done — {len(results)} match(es), {len(emails_sent)} email(s) sent")
    return jsonify({'results': results, 'total': len(results), 'emails_sent': emails_sent})


@app.route('/api/search/text', methods=['GET'])
def search_by_text():
    query  = request.args.get('q', '').strip()
    status = request.args.get('status', 'missing')
    if not query:
        persons = MissingPerson.query.filter_by(status=status).order_by(MissingPerson.reported_at.desc()).all()
        return jsonify({'results': [p.to_dict() for p in persons], 'total': len(persons)})
    like = f"%{query}%"
    persons = MissingPerson.query.filter(
        MissingPerson.status == status,
        db.or_(MissingPerson.name.ilike(like), MissingPerson.last_seen_location.ilike(like),
               MissingPerson.case_number.ilike(like), MissingPerson.description.ilike(like))
    ).order_by(MissingPerson.reported_at.desc()).all()
    return jsonify({'results': [p.to_dict() for p in persons], 'total': len(persons)})


@app.route('/api/persons', methods=['GET'])
def get_all_persons():
    page      = request.args.get('page', 1, type=int)
    per_page  = request.args.get('per_page', 12, type=int)
    status    = request.args.get('status', 'missing')
    paginated = MissingPerson.query.filter_by(status=status).order_by(
        MissingPerson.reported_at.desc()
    ).paginate(page=page, per_page=per_page, error_out=False)
    return jsonify({'results': [p.to_dict() for p in paginated.items],
                    'total': paginated.total, 'pages': paginated.pages, 'current_page': page})


@app.route('/api/persons/<person_id>', methods=['GET'])
def get_person(person_id):
    return jsonify(MissingPerson.query.get_or_404(person_id).to_dict())


@app.route('/api/persons/<person_id>/found', methods=['PUT'])
def mark_as_found(person_id):
    person = MissingPerson.query.get_or_404(person_id)
    person.status   = 'found'
    person.found_at = datetime.utcnow()
    db.session.commit()
    return jsonify({'message': 'Marked as found', 'case_number': person.case_number})


@app.route('/api/photo/<person_id>', methods=['GET'])
def get_photo(person_id):
    person = MissingPerson.query.get_or_404(person_id)
    if person.photo_path and os.path.exists(person.photo_path):
        return send_file(person.photo_path, mimetype='image/jpeg')
    return jsonify({'error': 'Photo not found'}), 404


@app.route('/api/stats', methods=['GET'])
def get_stats():
    total         = MissingPerson.query.count()
    missing       = MissingPerson.query.filter_by(status='missing').count()
    found         = MissingPerson.query.filter_by(status='found').count()
    today         = datetime.utcnow().date()
    today_reports = MissingPerson.query.filter(db.func.date(MissingPerson.reported_at) == today).count()
    try:
        emails_sent = EmailNotificationLog.query.filter_by(success=True).count()
    except Exception:
        emails_sent = 0
    return jsonify({'total': total, 'missing': missing, 'found': found,
                    'found_rate': round((found / total * 100) if total > 0 else 0, 1),
                    'today_reports': today_reports, 'emails_sent': emails_sent})


@app.route('/api/email-logs', methods=['GET'])
def get_email_logs():
    try:
        logs = EmailNotificationLog.query.order_by(EmailNotificationLog.sent_at.desc()).limit(50).all()
        return jsonify([{
            'id': l.id, 'person_id': l.person_id, 'recipient_email': l.recipient_email,
            'sent_at': l.sent_at.isoformat(), 'confidence': l.confidence,
            'search_location': l.search_location, 'latitude': l.latitude,
            'longitude': l.longitude, 'success': l.success, 'error_message': l.error_message
        } for l in logs])
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/persons/<person_id>/notify', methods=['POST'])
def manual_notify(person_id):
    person = MissingPerson.query.get_or_404(person_id)
    if not person.contact_email:
        return jsonify({'error': 'No email registered', 'success': False}), 400
    data       = request.get_json(silent=True) or {}
    confidence = data.get('confidence', 0)
    location   = data.get('location', 'Manual trigger from FindHope dashboard')
    lat        = data.get('latitude', None)
    lng        = data.get('longitude', None)
    ok, err    = send_match_notification(person, confidence, detection_location=location,
                                         latitude=lat, longitude=lng)
    log_email(person.id, person.contact_email, confidence, ok, err, location, lat, lng)
    if ok:
        return jsonify({'message': f'Email sent to {person.contact_email}', 'success': True})
    return jsonify({'error': err, 'success': False}), 500


# ─── Startup & Auto-migration ─────────────────────────────────────────────────
with app.app_context():
    db.create_all()
    migrations = [
        "ALTER TABLE missing_person ADD COLUMN email_notified BOOLEAN DEFAULT 0",
        "ALTER TABLE missing_person ADD COLUMN last_email_sent_at DATETIME",
        "ALTER TABLE email_notification_log ADD COLUMN latitude FLOAT",
        "ALTER TABLE email_notification_log ADD COLUMN longitude FLOAT",
    ]
    for sql in migrations:
        try:
            from sqlalchemy import text as sa_text
            db.session.execute(sa_text(sql))
            db.session.commit()
            print(f"[startup] Migration: {sql}")
        except Exception:
            pass  # column already exists

    print("[startup] ✅ Database ready")
    email_ok = not (EMAIL_SENDER.startswith("your_email") or EMAIL_PASSWORD.startswith("your_app"))
    print(f"[startup] Email configured : {email_ok}")
    print(f"[startup] Email cooldown   : {EMAIL_COOLDOWN_MINUTES} minutes")
    try:
        import face_recognition
        print("[startup] face_recognition : INSTALLED ✅")
    except ImportError:
        print("[startup] face_recognition : NOT INSTALLED ⚠ — run: pip install face_recognition")


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
