import os
import psycopg
from fastapi import FastAPI, HTTPException

app = FastAPI(title="Mundo OS", version="0.1.0")

@app.get("/api/health")
def health():
    try:
        with psycopg.connect(host="db", dbname="mundo_os", user="mundo_os", password=os.environ["DB_PASSWORD"], connect_timeout=3) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error:
        raise HTTPException(503, "Banco indisponível")
    return {"status": "ok", "database": "ok", "version": "0.1.0"}
