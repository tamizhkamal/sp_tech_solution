from fastapi import FastAPI, HTTPException, Depends, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel
from typing import Optional
import psycopg2
import psycopg2.extras
import os
import secrets
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

app = FastAPI(title="Nanban Electronics - Billing API")

allowed_origins_env = os.getenv("ALLOWED_ORIGINS")
if allowed_origins_env:
    allowed_origins = [origin.strip() for origin in allowed_origins_env.split(",") if origin.strip()]
else:
    allowed_origins = [
        "https://sptechsolution.co.in",
        "http://sptechsolution.co.in",
        "https://sp-tech-solution-cqrc.onrender.com",
        "http://localhost:8001",
        "http://127.0.0.1:8001",
        "http://localhost:5500",
        "http://127.0.0.1:5500",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "null",
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=r"https?://.*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

security = HTTPBasic()

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "sptech@admin123")


def verify_admin(credentials: HTTPBasicCredentials = Depends(security)):
    correct_username = secrets.compare_digest(credentials.username, ADMIN_USERNAME)
    correct_password = secrets.compare_digest(credentials.password, ADMIN_PASSWORD)
    if not (correct_username and correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


def _get_conn():
    return psycopg2.connect(
        host=os.getenv("DB_HOST"),
        database=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        port=int(os.getenv("DB_PORT", "5432")),
        sslmode=os.getenv("DB_SSLMODE", "require"),
        connect_timeout=10,
    )


def get_db():
    conn = _get_conn()
    try:
        yield conn
    finally:
        conn.close()


def init_db():
    conn = _get_conn()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS billing (
            id SERIAL PRIMARY KEY,
            customer_name VARCHAR(200) NOT NULL,
            phone VARCHAR(20) NOT NULL,
            address TEXT,
            category VARCHAR(100) DEFAULT 'Others',
            product VARCHAR(300) NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1,
            rate NUMERIC(10, 2) NOT NULL,
            total NUMERIC(10, 2) NOT NULL,
            gst NUMERIC(10, 2) DEFAULT 0,
            grand_total NUMERIC(10, 2) NOT NULL,
            bill_date DATE NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_deleted BOOLEAN DEFAULT FALSE
        )
    """)
    cursor.execute("""
        ALTER TABLE billing ADD COLUMN IF NOT EXISTS category VARCHAR(100) DEFAULT 'Others';
    """)
    cursor.execute("ALTER TABLE billing ALTER COLUMN product TYPE TEXT")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS quotations (
            id SERIAL PRIMARY KEY, customer_name VARCHAR(200) NOT NULL,
            phone VARCHAR(20) NOT NULL, address TEXT, category VARCHAR(100),
            product TEXT NOT NULL, quantity INTEGER NOT NULL, rate NUMERIC(10,2) NOT NULL,
            total NUMERIC(10,2) NOT NULL, gst NUMERIC(10,2) DEFAULT 0,
            grand_total NUMERIC(10,2) NOT NULL, bill_date DATE NOT NULL,
            converted_bill_id INTEGER REFERENCES billing(id), created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    cursor.close()
    conn.close()


@app.on_event("startup")
def startup():
    try:
        init_db()
        print("Database connected and table ready.")
    except Exception as exc:
        print(f"Database not reachable at startup: {exc}")


# ── Pydantic Models ──────────────────────────────────────────

from typing import Optional, Union

class BillingCreate(BaseModel):
    customer_name: str
    phone: str
    address: Optional[str] = ""
    category: Optional[str] = "Others"
    product: str
    quantity: Optional[Union[int, float]] = 1
    rate: Optional[float] = 0.0
    total: Optional[float] = None
    total_amount: Optional[float] = None
    gst: Optional[float] = 0.0
    grand_total: Optional[float] = None
    bill_date: str  # YYYY-MM-DD format


class BillingUpdate(BaseModel):
    customer_name: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    category: Optional[str] = None
    product: Optional[str] = None
    quantity: Optional[Union[int, float]] = None
    rate: Optional[float] = None
    total: Optional[float] = None
    total_amount: Optional[float] = None
    gst: Optional[float] = None
    grand_total: Optional[float] = None
    bill_date: Optional[str] = None


# ── Routes ───────────────────────────────────────────────────

@app.get("/quotations", dependencies=[Depends(verify_admin)])
def list_quotations(conn=Depends(get_db)):
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
        cursor.execute("SELECT * FROM quotations ORDER BY id DESC")
        return cursor.fetchall()


@app.post("/quotations", dependencies=[Depends(verify_admin)])
def create_quotation(data: BillingCreate, conn=Depends(get_db)):
    total = data.total if data.total is not None else (data.total_amount or 0)
    with conn.cursor() as cursor:
        cursor.execute("""INSERT INTO quotations (customer_name, phone, address, category, product,
            quantity, rate, total, gst, grand_total, bill_date)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (data.customer_name, data.phone, data.address, data.category, data.product,
             data.quantity, data.rate, total, data.gst, data.grand_total, data.bill_date))
        quotation_id = cursor.fetchone()[0]
    conn.commit()
    return {"id": quotation_id}


@app.put("/quotations/{quotation_id}", dependencies=[Depends(verify_admin)])
def update_quotation(quotation_id: int, data: BillingUpdate, conn=Depends(get_db)):
    fields = {k: v for k, v in data.dict().items() if v is not None}
    amount = fields.pop("total_amount", None)
    if "total" not in fields and amount is not None:
        fields["total"] = amount
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update")
    with conn.cursor() as cursor:
        cursor.execute("UPDATE quotations SET " + ", ".join(f"{k} = %s" for k in fields) +
                       " WHERE id = %s AND converted_bill_id IS NULL", list(fields.values()) + [quotation_id])
        if not cursor.rowcount:
            raise HTTPException(status_code=404, detail="Quotation not found or already converted")
    conn.commit()
    return {"message": "Quotation updated"}


@app.post("/quotations/{quotation_id}/convert", dependencies=[Depends(verify_admin)])
def convert_quotation(quotation_id: int, conn=Depends(get_db)):
    with conn.cursor() as cursor:
        cursor.execute("SELECT converted_bill_id FROM quotations WHERE id = %s FOR UPDATE", (quotation_id,))
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Quotation not found")
        if row[0] is not None:
            raise HTTPException(status_code=409, detail="Quotation already converted")
        cursor.execute("""INSERT INTO billing (customer_name, phone, address, category, product,
            quantity, rate, total, gst, grand_total, bill_date)
            SELECT customer_name, phone, address, category, product, quantity, rate, total,
            gst, grand_total, bill_date FROM quotations WHERE id = %s RETURNING id""", (quotation_id,))
        bill_id = cursor.fetchone()[0]
        cursor.execute("UPDATE quotations SET converted_bill_id = %s WHERE id = %s", (bill_id, quotation_id))
    conn.commit()
    return {"id": bill_id}

@app.get("/")
def root():
    return {"message": "Nanban Electronics Billing API is running"}


@app.get("/auth/check", dependencies=[Depends(verify_admin)])
def auth_check():
    return {"message": "Authentication successful"}


@app.post("/billing", dependencies=[Depends(verify_admin)])
def create_bill(data: BillingCreate, conn=Depends(get_db)):
    qty = int(data.quantity or 1)
    rate_val = float(data.rate or 0.0)
    tot = data.total if data.total is not None else (data.total_amount if data.total_amount is not None else (qty * rate_val))
    gst_val = float(data.gst or 0.0)
    grand = data.grand_total if data.grand_total is not None else (tot + gst_val)

    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO billing
            (customer_name, phone, address, category, product, quantity, rate, total, gst, grand_total, bill_date)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
    """, (
        data.customer_name, data.phone, data.address or "", data.category or "Others",
        data.product, qty, rate_val,
        tot, gst_val, grand, data.bill_date
    ))
    new_id = cursor.fetchone()[0]
    conn.commit()
    cursor.close()
    return {"message": "Bill created successfully", "id": new_id}


@app.get("/billing", dependencies=[Depends(verify_admin)])
def get_all_bills(conn=Depends(get_db)):
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute("""
        SELECT * FROM billing
        WHERE is_deleted = FALSE
        ORDER BY created_at DESC
    """)
    bills = cursor.fetchall()
    cursor.close()
    return bills


@app.get("/billing/{bill_id}", dependencies=[Depends(verify_admin)])
def get_bill(bill_id: int, conn=Depends(get_db)):
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute("SELECT * FROM billing WHERE id = %s AND is_deleted = FALSE", (bill_id,))
    bill = cursor.fetchone()
    cursor.close()
    if not bill:
        raise HTTPException(status_code=404, detail="Bill not found")
    return bill


@app.put("/billing/{bill_id}", dependencies=[Depends(verify_admin)])
def update_bill(bill_id: int, data: BillingUpdate, conn=Depends(get_db)):
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM billing WHERE id = %s AND is_deleted = FALSE", (bill_id,))
    if not cursor.fetchone():
        cursor.close()
        raise HTTPException(status_code=404, detail="Bill not found")

    fields = {k: v for k, v in data.dict().items() if v is not None}
    total_amount = fields.pop("total_amount", None)
    if "total" not in fields and total_amount is not None:
        fields["total"] = total_amount
    if not fields:
        cursor.close()
        raise HTTPException(status_code=400, detail="No fields to update")

    set_clause = ", ".join([f"{k} = %s" for k in fields])
    values = list(fields.values()) + [bill_id]
    cursor.execute(f"UPDATE billing SET {set_clause} WHERE id = %s", values)
    conn.commit()
    cursor.close()
    return {"message": "Bill updated successfully"}


@app.delete("/billing/{bill_id}", dependencies=[Depends(verify_admin)])
def soft_delete_bill(bill_id: int, conn=Depends(get_db)):
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM billing WHERE id = %s AND is_deleted = FALSE", (bill_id,))
    if not cursor.fetchone():
        cursor.close()
        raise HTTPException(status_code=404, detail="Bill not found")

    cursor.execute("UPDATE billing SET is_deleted = TRUE WHERE id = %s", (bill_id,))
    conn.commit()
    cursor.close()
    return {"message": "Bill deleted successfully"}


@app.get("/billing/stats/summary", dependencies=[Depends(verify_admin)])
def get_summary(conn=Depends(get_db)):
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute("""
        SELECT
            COUNT(*) AS total_bills,
            COALESCE(SUM(grand_total), 0) AS total_revenue,
            COALESCE(SUM(gst), 0) AS total_gst
        FROM billing
        WHERE is_deleted = FALSE
    """)
    summary = cursor.fetchone()
    cursor.close()
    return summary
