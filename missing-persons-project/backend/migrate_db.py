"""
Database Migration Script — run once to upgrade existing DB.
Usage: python migrate_db.py
"""
import sqlite3, os

DB_PATH = os.path.join(os.path.abspath(os.path.dirname(__file__)), 'missing_persons.db')

def migrate():
    if not os.path.exists(DB_PATH):
        print("No DB found — will be created fresh when app.py starts."); return

    conn   = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    steps = [
        ("missing_person",        "email_notified",     "ALTER TABLE missing_person ADD COLUMN email_notified BOOLEAN DEFAULT 0"),
        ("missing_person",        "last_email_sent_at", "ALTER TABLE missing_person ADD COLUMN last_email_sent_at DATETIME"),
        ("email_notification_log","latitude",           "ALTER TABLE email_notification_log ADD COLUMN latitude FLOAT"),
        ("email_notification_log","longitude",          "ALTER TABLE email_notification_log ADD COLUMN longitude FLOAT"),
    ]

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS email_notification_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id VARCHAR(36) NOT NULL,
            recipient_email VARCHAR(120) NOT NULL,
            sent_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            confidence FLOAT, search_location VARCHAR(200),
            latitude FLOAT, longitude FLOAT,
            success BOOLEAN DEFAULT 0, error_message TEXT
        )""")
    print("✅ email_notification_log table ready")

    for table, col, sql in steps:
        try:
            cursor.execute(sql); conn.commit()
            print(f"✅ Added  {table}.{col}")
        except sqlite3.OperationalError as e:
            if "duplicate column" in str(e).lower():
                print(f"⏭  Skip  {table}.{col} (already exists)")
            else:
                print(f"❌ Error {table}.{col}: {e}")

    conn.close()
    print("\n✅ Migration complete — restart app.py")

if __name__ == '__main__':
    migrate()
