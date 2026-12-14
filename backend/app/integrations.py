"""Independent, tenant-scoped machine API. Tokens never grant interactive session access."""
import secrets
from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal
from app.main import db,admin,digest
from app.workflow import Order,order_values,validate_queue
router=APIRouter(prefix="/api")
SCOPES={"customers:read","equipment:read","orders:read","orders:write","catalog:read"}
def migrate(c):
    c.execute("""
    CREATE TABLE IF NOT EXISTS integration_settings(company_id bigint PRIMARY KEY REFERENCES companies(id),enabled boolean NOT NULL DEFAULT false);
    CREATE TABLE IF NOT EXISTS integration_clients(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,company_id bigint NOT NULL REFERENCES companies(id),name text NOT NULL,description text NOT NULL DEFAULT '',scopes text[] NOT NULL,active boolean NOT NULL DEFAULT true,token_hash text UNIQUE,token_prefix text,expires_at timestamptz,last_used_at timestamptz,created_at timestamptz NOT NULL DEFAULT now(),UNIQUE(company_id,name));
    CREATE TABLE IF NOT EXISTS integration_events(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,company_id bigint NOT NULL REFERENCES companies(id),client_id bigint NOT NULL REFERENCES integration_clients(id),action text NOT NULL,order_id bigint REFERENCES work_orders(id),created_at timestamptz NOT NULL DEFAULT now());
    """)
class Settings(BaseModel):
    enabled:bool
class Client(BaseModel):
    model_config=ConfigDict(str_strip_whitespace=True,extra="forbid")
    name:str=Field(min_length=2,max_length=120)
    description:str=Field(default="",max_length=500)
    scopes:list[str]=Field(min_length=1,max_length=10)
    active:bool=True
class TokenRequest(BaseModel):
    days:int=Field(default=30,ge=1,le=365)
def validate_scopes(d):
    if not set(d.scopes)<=SCOPES:raise HTTPException(422,"Escopo inválido")
    return sorted(set(d.scopes))
PUBLIC="id,name,description,scopes,active,token_prefix,expires_at,last_used_at,created_at,(token_hash IS NOT NULL AND expires_at>now()) AS token_valid"
@router.get("/integrations")
def settings(u=Depends(admin)):
    with db() as c:
        row=c.execute("SELECT enabled FROM integration_settings WHERE company_id=%s",(u["company_id"],)).fetchone()
        clients=c.execute("SELECT "+PUBLIC+" FROM integration_clients WHERE company_id=%s ORDER BY name",(u["company_id"],)).fetchall()
        events=c.execute("SELECT e.action,e.order_id,e.created_at,cl.name AS client FROM integration_events e JOIN integration_clients cl ON cl.id=e.client_id WHERE e.company_id=%s ORDER BY e.id DESC LIMIT 100",(u["company_id"],)).fetchall()
        for client in clients:client["scopes"]=[scope for scope in client["scopes"] if scope in SCOPES]
        return {"enabled":bool(row and row["enabled"]),"clients":clients,"scopes":sorted(SCOPES),"events":events}
@router.put("/integrations")
def activate(d:Settings,u=Depends(admin)):
    with db() as c:c.execute("INSERT INTO integration_settings(company_id,enabled) VALUES(%s,%s) ON CONFLICT(company_id) DO UPDATE SET enabled=excluded.enabled",(u["company_id"],d.enabled))
    return {"enabled":d.enabled}
@router.post("/integrations/clients",status_code=201)
def create_client(d:Client,u=Depends(admin)):
    import psycopg
    try:
        with db() as c:return c.execute("INSERT INTO integration_clients(company_id,name,description,scopes,active) VALUES(%s,%s,%s,%s,%s) RETURNING "+PUBLIC,(u["company_id"],d.name,d.description,validate_scopes(d),d.active)).fetchone()
    except psycopg.errors.UniqueViolation:raise HTTPException(409,"Nome já cadastrado")
@router.put("/integrations/clients/{i}")
def edit_client(i:int,d:Client,u=Depends(admin)):
    import psycopg
    try:
        with db() as c:
            r=c.execute("UPDATE integration_clients SET name=%s,description=%s,scopes=%s,active=%s WHERE company_id=%s AND id=%s RETURNING "+PUBLIC,(d.name,d.description,validate_scopes(d),d.active,u["company_id"],i)).fetchone()
            if not r:raise HTTPException(404,"Cliente de API inexistente")
            return r
    except psycopg.errors.UniqueViolation:raise HTTPException(409,"Nome já cadastrado")
@router.post("/integrations/clients/{i}/token")
def issue(i:int,d:TokenRequest,u=Depends(admin)):
    token="mos_"+secrets.token_urlsafe(40)
    with db() as c:
        row=c.execute("UPDATE integration_clients SET token_hash=%s,token_prefix=%s,expires_at=now()+%s*interval '1 day',last_used_at=NULL WHERE company_id=%s AND id=%s AND active RETURNING expires_at",(digest(token),token[:12],d.days,u["company_id"],i)).fetchone()
        if not row:raise HTTPException(404,"Cliente de API inexistente ou inativo")
    from fastapi.responses import JSONResponse
    return JSONResponse({"token":token,"expires_at":row["expires_at"].isoformat()},headers={"Cache-Control":"no-store"})
@router.post("/integrations/clients/{i}/revoke")
def revoke(i:int,u=Depends(admin)):
    with db() as c:
        r=c.execute("UPDATE integration_clients SET token_hash=NULL,token_prefix=NULL,expires_at=NULL WHERE company_id=%s AND id=%s RETURNING id",(u["company_id"],i)).fetchone()
        if not r:raise HTTPException(404,"Cliente de API inexistente")
    return {"ok":True}
def authenticate(c,authorization,scope):
    if not authorization.startswith("Bearer mos_"):raise HTTPException(401,"Token de integração inválido")
    row=c.execute("""SELECT cl.id,cl.company_id,cl.scopes FROM integration_clients cl JOIN integration_settings s ON s.company_id=cl.company_id AND s.enabled WHERE cl.token_hash=%s AND cl.active AND cl.expires_at>now()""",(digest(authorization[7:]),)).fetchone()
    if not row:raise HTTPException(401,"Token inválido, expirado ou API desativada")
    if scope not in row["scopes"]:raise HTTPException(403,"Escopo não autorizado")
    c.execute("UPDATE integration_clients SET last_used_at=now() WHERE id=%s",(row["id"],))
    return row
def log(c,u,action,order_id=None):
    c.execute("INSERT INTO integration_events(company_id,client_id,action,order_id) VALUES(%s,%s,%s,%s)",(u["company_id"],u["id"],action,order_id))
@router.get("/integration/v1/{resource}")
def list_resource(resource:Literal["customers","equipment","catalog","orders"],limit:int=100,offset:int=0,authorization:str=Header(default="")):
    if not 1<=limit<=200 or offset<0:raise HTTPException(422,"Paginação inválida")
    columns={"customers":"id,name,kind,document,email,phone","sites":"id,customer_id,name,address","equipment":"id,site_id,name,kind,brand,model,serial,location","catalog":"id,category,name","orders":"id,customer_id,equipment_id,technician_id,title,description,kind,priority,status,scheduled_at,created_at,approved_at,service_address"}
    table="work_orders" if resource=="orders" else resource
    with db() as c:
        u=authenticate(c,authorization,resource+":read")
        if resource=="equipment":
            rows=c.execute("SELECT e.id,s.customer_id,e.name,e.kind,e.brand,e.model,e.serial,e.location FROM equipment e JOIN sites s ON s.id=e.site_id AND s.company_id=e.company_id WHERE e.company_id=%s ORDER BY e.id LIMIT %s OFFSET %s",(u["company_id"],limit,offset)).fetchall()
            return {"items":rows,"limit":limit,"offset":offset}
        rows=c.execute(f"SELECT {columns[resource]} FROM {table} WHERE company_id=%s ORDER BY id LIMIT %s OFFSET %s",(u["company_id"],limit,offset)).fetchall()
        return {"items":rows,"limit":limit,"offset":offset}
@router.post("/integration/v1/orders",status_code=201)
def create_order(d:Order,authorization:str=Header(default="")):
    with db() as c:
        u=authenticate(c,authorization,"orders:write");cid=u["company_id"]
        validate_queue(c,u,d.queue_id)
        v=order_values(c,u,d);cols=",".join(v);p=",".join(["%s"]*(len(v)+1))
        r=c.execute(f"INSERT INTO work_orders(company_id,{cols},request_source) VALUES({p},'integration') RETURNING id,status",(cid,*v.values())).fetchone()
        log(c,u,"order_created",r["id"])
        return r
