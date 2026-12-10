import os, secrets, hashlib, hmac
from contextlib import asynccontextmanager
from datetime import datetime
import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Depends, Header
from pydantic import BaseModel, Field
from typing import Literal

def db():
    return psycopg.connect(host="db", dbname="mundo_os", user="mundo_os", password=os.environ["DB_PASSWORD"], connect_timeout=5, row_factory=dict_row)

def password_hash(value, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ":" + hashlib.pbkdf2_hmac("sha256", value.encode(), bytes.fromhex(salt), 600000).hex()

def verify(value, stored):
    return hmac.compare_digest(password_hash(value, stored.split(":")[0]), stored)

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

@asynccontextmanager
async def lifespan(app):
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS companies(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, name text NOT NULL);
CREATE TABLE IF NOT EXISTS users(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, company_id bigint NOT NULL REFERENCES companies(id), name text NOT NULL, email text UNIQUE NOT NULL, password_hash text NOT NULL, role text NOT NULL CHECK(role IN ('admin','supervisor','technician','finance')), active boolean NOT NULL DEFAULT true);
CREATE TABLE IF NOT EXISTS sessions(token_hash text PRIMARY KEY, user_id bigint NOT NULL REFERENCES users(id), expires_at timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS login_limits(email text PRIMARY KEY, attempts integer NOT NULL, until_at timestamptz NOT NULL);
""")
    yield

app = FastAPI(title="Mundo OS", version="0.2.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

class Login(BaseModel):
    email: str = Field(min_length=3,max_length=254)
    password: str = Field(min_length=1,max_length=128)

class NewUser(Login):
    name: str = Field(min_length=2,max_length=120)
    password: str = Field(min_length=12,max_length=128)
    role: Literal["admin","supervisor","technician","finance"]

class Company(BaseModel):
    name: str = Field(min_length=2,max_length=120)

def current(authorization: str = Header(default="")):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401,"Sessão inválida")
    with db() as c:
        u = c.execute("""SELECT u.id,u.name,u.email,u.role,u.company_id,c.name AS company FROM sessions s JOIN users u ON u.id=s.user_id JOIN companies c ON c.id=u.company_id WHERE s.token_hash=%s AND s.expires_at>now() AND u.active""",(digest(authorization[7:]),)).fetchone()
    if not u:
        raise HTTPException(401,"Sessão inválida")
    return u

def admin(u=Depends(current)):
    if u["role"]!="admin":
        raise HTTPException(403,"Acesso restrito")
    return u

@app.get("/api/health")
def health():
    with db() as c:
        c.execute("SELECT 1")
    return {"status":"ok","database":"ok","version":"0.2.0"}

@app.post("/api/login")
def login(data: Login):
    email=data.email.strip().lower()
    with db() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",(email,))
        limit=c.execute("SELECT attempts FROM login_limits WHERE email=%s AND until_at>now()", (email,)).fetchone()
        if limit and limit["attempts"]>=5:
            raise HTTPException(429,"Aguarde 15 minutos")
        u=c.execute("SELECT * FROM users WHERE email=%s AND active",(email,)).fetchone()
        if not u or not verify(data.password,u["password_hash"]):
            c.execute("""INSERT INTO login_limits VALUES(%s,1,now()+interval '15 minutes') ON CONFLICT(email) DO UPDATE SET attempts=CASE WHEN login_limits.until_at>now() THEN login_limits.attempts+1 ELSE 1 END, until_at=CASE WHEN login_limits.until_at>now() THEN login_limits.until_at ELSE now()+interval '15 minutes' END""",(email,))
            c.commit()
            raise HTTPException(401,"Credenciais inválidas")
        c.execute("DELETE FROM login_limits WHERE email=%s",(email,))
        c.execute("DELETE FROM sessions WHERE expires_at<=now()")
        token=secrets.token_urlsafe(32)
        c.execute("INSERT INTO sessions VALUES(%s,%s,now()+interval '8 hours')",(digest(token),u["id"]))
    return {"token":token}

@app.get("/api/me")
def me(u=Depends(current)):
    return u

@app.post("/api/logout")
def logout(authorization: str=Header(default=""),u=Depends(current)):
    with db() as c:
        c.execute("DELETE FROM sessions WHERE token_hash=%s",(digest(authorization[7:]),))
    return {"ok":True}

@app.get("/api/users")
def users(u=Depends(admin)):
    with db() as c:
        return c.execute("SELECT id,name,email,role,active FROM users WHERE company_id=%s ORDER BY name",(u["company_id"],)).fetchall()

@app.post("/api/users",status_code=201)
def add_user(data:NewUser,u=Depends(admin)):
    try:
        with db() as c:
            return c.execute("INSERT INTO users(company_id,name,email,password_hash,role) VALUES(%s,%s,%s,%s,%s) RETURNING id,name,email,role",(u["company_id"],data.name.strip(),data.email.strip().lower(),password_hash(data.password),data.role)).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409,"E-mail já cadastrado")

@app.patch("/api/company")
def company(data:Company,u=Depends(admin)):
    with db() as c:
        c.execute("UPDATE companies SET name=%s WHERE id=%s",(data.name.strip(),u["company_id"]))
    return {"ok":True}
