import os, secrets, hashlib, hmac
from contextlib import asynccontextmanager
from datetime import datetime
import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Depends, Header, Request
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
CREATE TABLE IF NOT EXISTS users(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, company_id bigint NOT NULL REFERENCES companies(id), name text NOT NULL, email text UNIQUE NOT NULL, password_hash text NOT NULL, role text NOT NULL CHECK(role IN ('admin','supervisor','technician','finance','operator')), active boolean NOT NULL DEFAULT true);
CREATE TABLE IF NOT EXISTS sessions(token_hash text PRIMARY KEY, user_id bigint NOT NULL REFERENCES users(id), expires_at timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS login_limits(email text PRIMARY KEY, attempts integer NOT NULL, until_at timestamptz NOT NULL);

CREATE TABLE IF NOT EXISTS customers(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, company_id bigint NOT NULL REFERENCES companies(id), name text NOT NULL, document text NOT NULL DEFAULT '', email text NOT NULL DEFAULT '', phone text NOT NULL DEFAULT '', kind text NOT NULL CHECK(kind IN ('PF','PJ')), UNIQUE(company_id,id));
CREATE TABLE IF NOT EXISTS sites(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, company_id bigint NOT NULL, customer_id bigint NOT NULL, name text NOT NULL, address text NOT NULL, UNIQUE(company_id,id), FOREIGN KEY(company_id,customer_id) REFERENCES customers(company_id,id));
CREATE TABLE IF NOT EXISTS catalog(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, company_id bigint NOT NULL REFERENCES companies(id), category text NOT NULL CHECK(category IN ('equipment','brand','service')), name text NOT NULL, UNIQUE(company_id,category,name));
CREATE TABLE IF NOT EXISTS equipment(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, company_id bigint NOT NULL, site_id bigint NOT NULL, name text NOT NULL, kind text NOT NULL, brand text NOT NULL DEFAULT '', model text NOT NULL DEFAULT '', serial text NOT NULL DEFAULT '', location text NOT NULL DEFAULT '', FOREIGN KEY(company_id,site_id) REFERENCES sites(company_id,id));
""")
        c.execute("""CREATE TABLE IF NOT EXISTS custom_profiles(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,company_id bigint NOT NULL REFERENCES companies(id),name text NOT NULL,base_role text NOT NULL CHECK(base_role IN ('admin','supervisor','technician','finance','operator')),modules text[] NOT NULL,UNIQUE(company_id,name))""")
        c.execute("ALTER TABLE custom_profiles DROP CONSTRAINT IF EXISTS custom_profiles_base_role_check")
        c.execute("ALTER TABLE custom_profiles ADD CONSTRAINT custom_profiles_base_role_check CHECK(base_role IN ('admin','supervisor','technician','finance','operator'))")
        c.execute("""CREATE TABLE IF NOT EXISTS standard_profile_settings(company_id bigint NOT NULL REFERENCES companies(id),profile_id text NOT NULL, name text NOT NULL,base_role text NOT NULL CHECK(base_role IN ('admin','supervisor','technician','finance','operator')),modules text[] NOT NULL,PRIMARY KEY(company_id,profile_id))""")
        c.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check")
        c.execute("ALTER TABLE users ADD CONSTRAINT users_role_check CHECK(role IN ('admin','supervisor','technician','finance','operator'))")
        c.execute("ALTER TABLE standard_profile_settings DROP CONSTRAINT IF EXISTS standard_profile_settings_base_role_check")
        c.execute("ALTER TABLE standard_profile_settings ADD CONSTRAINT standard_profile_settings_base_role_check CHECK(base_role IN ('admin','supervisor','technician','finance','operator'))")
        c.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS default_profile text")
        c.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS roles text[]")
        c.execute("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS active_role text")
        c.execute("UPDATE users SET roles=ARRAY[role] WHERE roles IS NULL")
        c.execute("UPDATE sessions s SET active_role=COALESCE(u.default_profile,u.role) FROM users u WHERE s.user_id=u.id AND s.active_role IS NULL")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS legal_name text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS tax_id text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS state_registration text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS municipal_registration text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS phone text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS email text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS website text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS postal_code text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS street text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS street_number text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS complement text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS district text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS city text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS state text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS logo text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS trade_name text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS state_registration text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS municipal_registration text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS contact_name text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS alternate_phone text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS billing_email text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS postal_code text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS street text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS street_number text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS complement text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS district text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS city text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS state text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS notes text NOT NULL DEFAULT ''")
        from app.workflow import migrate
        migrate(c)
        from app.communications import migrate as migrate_communications
        migrate_communications(c)
        from app.operations import migrate as migrate_operations
        migrate_operations(c)
        from app.integrations import migrate as migrate_integrations
        migrate_integrations(c)
        from app.import_wizard import migrate as migrate_import_wizard
        migrate_import_wizard(c)
    yield

app = FastAPI(title="Mundo OS", version="1.1.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

@app.middleware("http")
async def prevent_api_cache(request:Request,call_next):
    # SerSeguro does not expose these modules, even to a previous portal token or administrator.
    path=request.url.path.rstrip("/")
    disabled=("/api/portal","/api/operations/portal","/api/operations/contracts","/api/operations/templates","/api/records/contracts","/api/records/catalog","/api/integrations","/api/integration")
    parts=path.split("/")
    if any(path==prefix or path.startswith(prefix+"/") for prefix in disabled) or (len(parts)>=5 and parts[1:3]==["api","orders"] and parts[4]=="checklist"):
        from fastapi.responses import JSONResponse
        response=JSONResponse({"detail":"Recurso indisponível na edição SerSeguro"},status_code=404)
    else:
        response=await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"]="no-store, private"
        response.headers["Pragma"]="no-cache"
    return response


class Login(BaseModel):
    email: str = Field(min_length=3,max_length=254)
    password: str = Field(min_length=1,max_length=128)

BUILTINS={"admin":"Administrador","supervisor":"Supervisor","technician":"Técnico","finance":"Financeiro","operator":"Operador"}
COMMON=["orders","agenda","reports","customers","equipment"]
MODULES={"admin":COMMON+["inventory","finance","audit","users","profiles","company","communications","queues"],"supervisor":COMMON+["inventory","audit","queues"],"technician":COMMON,"finance":COMMON+["finance"],"operator":["orders","agenda","customers","equipment"]}
Role=str
def available_profiles(c,cid):
    rows=[{"id":k,"name":v,"base_role":k,"modules":MODULES[k],"builtin":True} for k,v in BUILTINS.items()]
    rows += [{"id":"custom:"+str(r["id"]),"name":r["name"],"base_role":r["base_role"],"modules":r["modules"],"builtin":False} for r in c.execute("SELECT * FROM custom_profiles WHERE company_id=%s ORDER BY name",(cid,)).fetchall()]
    overrides={r["profile_id"]:r for r in c.execute("SELECT * FROM standard_profile_settings WHERE company_id=%s",(cid,)).fetchall()}
    for r in rows:
        if r["id"] in overrides:
            v=overrides[r["id"]];r.update(name=v["name"],base_role=v["base_role"],modules=v["modules"],configured=True)
        r["modules"]=[module for module in r["modules"] if module not in ("sites","contracts","checklists","portalAdmin","catalog","integrations")]
        r["base_modules"]=MODULES
        r["available_modules"]=MODULES[r["base_role"]] if r["id"]=="admin" else [m for m in MODULES[r["base_role"]] if m not in ("users","profiles")]
    return {r["id"]:r for r in rows}
def access(u,module):
    return module in u.get("modules",MODULES.get(u["role"],[]))
def profile_guard(u,request):
    if request is None or (u["active_profile"] in BUILTINS and not u.get("configured") and u["role"]!="operator"):return
    path=request.url.path.removeprefix("/api/")
    parts=path.split("/")
    if path in ("me","me/profile","logout","dashboard","dashboard/overview"):return
    first=parts[0]
    required=[]
    if first in ("users","profiles","company","communications"):required=[first]
    elif path=="equipment/options":required=["equipment"]
    elif first=="records" and len(parts)>1:required=[parts[1]]
    elif first=="reports":required=["reports"]
    elif first=="audit":required=["audit"]
    elif first=="technicians":required=["orders","queues"]
    elif first=="queues":required=["queues"] if request.method!="GET" else ["queues","orders"]
    elif first=="search":return
    elif first=="orders":
        if len(parts)>2 and (parts[2] in ("bill","pay") or (u["role"]=="finance" and parts[2] in ("quote","message","warranty") and request.method!="GET")):required=["finance"]
        elif request.method=="POST" and len(parts)==1:required=["orders"]
        else:required=["orders","finance"] if len(parts)<=2 or (len(parts)>2 and parts[2] in ("pdf","operations","attachments","message")) else ["orders"]
    elif first=="operations" and len(parts)>1:
        key=parts[1]
        required={"dashboard":["agenda","orders"],"catalogs":["inventory","orders","finance"],"inventory":["inventory"],"equipment":["equipment"]}.get(key,[])
    if not required or not any(access(u,m) for m in required):raise HTTPException(403,"Módulo não autorizado para o perfil ativo")

class ProfileDefinition(BaseModel):
    name:str=Field(min_length=2,max_length=100)
    base_role:Literal["admin","supervisor","technician","finance","operator"]
    modules:list[str]=Field(default_factory=list,max_length=20)

def validate_definition(d,profile_id=None):
    if len(d.name.strip())<2 or not set(d.modules)<=set(MODULES[d.base_role]):raise HTTPException(422,"Permissões incompatíveis com o perfil base")
    if profile_id=="admin":
        if d.base_role!="admin" or not {"users","profiles"}<=set(d.modules):raise HTTPException(422,"Mantenha Usuários e Perfis no Administrador para evitar perda de acesso")
    elif set(d.modules)&{"users","profiles"}:raise HTTPException(422,"Gestão de usuários e perfis reservada ao Administrador padrão")
    return list(dict.fromkeys(d.modules))
def unique_profile_name(c,cid,name,exclude=None):
    if any(p["id"]!=exclude and p["name"].casefold()==name.strip().casefold() for p in available_profiles(c,cid).values()):raise HTTPException(409,"Nome de perfil já cadastrado")

class Profiles(BaseModel):
    role: Role
    roles: list[Role]|None = Field(default=None,min_length=1,max_length=40)

def profile_values(data,c,cid):
    roles=list(dict.fromkeys(data.roles if data.roles is not None else [data.role]))
    if data.role not in roles:raise HTTPException(422,"O perfil padrão deve estar entre os perfis atribuídos")
    available=available_profiles(c,cid)
    if any(r not in available for r in roles):raise HTTPException(422,"Perfil inexistente nesta empresa")
    return roles,available[data.role]["base_role"]

class SwitchProfile(BaseModel):
    role: Role

class NewUser(Login):
    name: str = Field(min_length=2,max_length=120)
    password: str = Field(min_length=12,max_length=128)
    role: Role
    roles: list[Role]|None = Field(default=None,min_length=1,max_length=40)

class Company(BaseModel):
    name: str = Field(min_length=2,max_length=120)
    legal_name: str | None = Field(default=None,max_length=160)
    tax_id: str | None = Field(default=None,max_length=160)
    state_registration: str | None = Field(default=None,max_length=160)
    municipal_registration: str | None = Field(default=None,max_length=160)
    phone: str | None = Field(default=None,max_length=160)
    email: str | None = Field(default=None,max_length=160)
    website: str | None = Field(default=None,max_length=160)
    postal_code: str | None = Field(default=None,max_length=160)
    street: str | None = Field(default=None,max_length=240)
    street_number: str | None = Field(default=None,max_length=160)
    complement: str | None = Field(default=None,max_length=160)
    district: str | None = Field(default=None,max_length=160)
    city: str | None = Field(default=None,max_length=160)
    state: str | None = Field(default=None,max_length=2)
    logo: str | None = Field(default=None,max_length=400000)

def current(authorization: str = Header(default=""),request:Request=None):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401,"Sessão inválida")
    with db() as c:
        u = c.execute("""SELECT u.id,u.name,u.email,CASE WHEN s.active_role=ANY(COALESCE(u.roles,ARRAY[u.role])) THEN s.active_role ELSE COALESCE(u.default_profile,u.role) END AS role,COALESCE(u.roles,ARRAY[u.role]) AS roles,COALESCE(u.default_profile,u.role) AS default_role,u.company_id,c.name AS company FROM sessions s JOIN users u ON u.id=s.user_id JOIN companies c ON c.id=u.company_id WHERE s.token_hash=%s AND s.expires_at>now() AND u.active""",(digest(authorization[7:]),)).fetchone()
    if not u:
        raise HTTPException(401,"Sessão inválida")
    with db() as c: available=available_profiles(c,u["company_id"])
    active=available.get(u["role"])
    if not active:raise HTTPException(401,"Perfil indisponível")
    u["configured"]=active.get("configured",False);u["active_profile"]=active["id"];u["role"]=active["base_role"];u["modules"]=active["modules"];u["profile_names"]={k:available[k]["name"] for k in u["roles"] if k in available}
    profile_guard(u,request)
    return u

def admin(u=Depends(current)):
    if u["role"]!="admin":
        raise HTTPException(403,"Acesso restrito")
    return u

@app.get("/api/health")
def health():
    with db() as c:
        c.execute("SELECT 1")
    return {"status":"ok","database":"ok","version":app.version,"edition":"serseguro"}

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
        c.execute("INSERT INTO sessions(token_hash,user_id,expires_at,active_role) VALUES(%s,%s,now()+interval '8 hours',%s)",(digest(token),u["id"],u["default_profile"] or u["role"]))
    return {"token":token}

@app.get("/api/me")
def me(u=Depends(current)):
    return u

@app.post("/api/me/profile")
def switch_profile(data:SwitchProfile,authorization:str=Header(default=""),u=Depends(current)):
    with db() as c:
        row=c.execute("SELECT role,COALESCE(roles,ARRAY[role]) AS roles FROM users WHERE id=%s AND company_id=%s AND active FOR UPDATE",(u["id"],u["company_id"])).fetchone()
        if not row or data.role not in row["roles"]:raise HTTPException(403,"Perfil não atribuído")
        c.execute("UPDATE sessions SET active_role=%s WHERE token_hash=%s AND user_id=%s",(data.role,digest(authorization[7:]),u["id"]))
    return current(authorization)

@app.post("/api/logout")
def logout(authorization: str=Header(default=""),u=Depends(current)):
    with db() as c:
        c.execute("DELETE FROM sessions WHERE token_hash=%s",(digest(authorization[7:]),))
    return {"ok":True}

@app.get("/api/users")
def users(u=Depends(admin)):
    with db() as c:
        return c.execute("SELECT id,name,email,COALESCE(default_profile,role) AS role,COALESCE(roles,ARRAY[role]) AS roles,active FROM users WHERE company_id=%s ORDER BY name",(u["company_id"],)).fetchall()

@app.post("/api/users",status_code=201)
def add_user(data:NewUser,u=Depends(admin)):
    try:
        with db() as c:
            roles,base=profile_values(data,c,u["company_id"])
            return c.execute("INSERT INTO users(company_id,name,email,password_hash,role,roles,default_profile) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id,name,email,COALESCE(default_profile,role) AS role,roles",(u["company_id"],data.name.strip(),data.email.strip().lower(),password_hash(data.password),base,roles,data.role)).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409,"E-mail já cadastrado")

@app.put("/api/users/{i}/profiles")
def update_profiles(i:int,data:Profiles,u=Depends(admin)):
    with db() as c:
        roles,base=profile_values(data,c,u["company_id"])
        # Serialize changes to administrator grants for this company.
        c.execute("SELECT id FROM companies WHERE id=%s FOR UPDATE",(u["company_id"],))
        row=c.execute("SELECT id,COALESCE(roles,ARRAY[role]) AS roles FROM users WHERE id=%s AND company_id=%s FOR UPDATE",(i,u["company_id"])).fetchone()
        if not row:raise HTTPException(404,"Usuário inexistente")
        if i==u["id"] and "admin" not in roles:raise HTTPException(422,"Não é possível remover seu próprio perfil administrador")
        c.execute("UPDATE users SET role=%s,roles=%s,default_profile=%s WHERE id=%s",(base,roles,data.role,i))
        c.execute("UPDATE sessions SET active_role=NULL WHERE user_id=%s AND active_role IS NOT NULL AND NOT (active_role=ANY(%s::text[]))",(i,roles))
    return {"ok":True,"roles":roles,"role":data.role}

@app.get("/api/profiles")
def profiles(u=Depends(admin)):
    with db() as c:return list(available_profiles(c,u["company_id"]).values())

@app.post("/api/profiles",status_code=201)
def create_profile(data:ProfileDefinition,u=Depends(admin)):
    modules=validate_definition(data)
    try:
        with db() as c:
            c.execute("SELECT id FROM companies WHERE id=%s FOR UPDATE",(u["company_id"],))
            unique_profile_name(c,u["company_id"],data.name)
            r=c.execute("INSERT INTO custom_profiles(company_id,name,base_role,modules) VALUES(%s,%s,%s,%s) RETURNING id",(u["company_id"],data.name.strip(),data.base_role,modules)).fetchone()
            return {"id":"custom:"+str(r["id"])}
    except psycopg.errors.UniqueViolation:raise HTTPException(409,"Nome de perfil já cadastrado")

@app.put("/api/profiles/{i}")
def edit_profile(i:str,data:ProfileDefinition,u=Depends(admin)):
    profile_id=i if i in BUILTINS or i.startswith("custom:") else "custom:"+i
    modules=validate_definition(data,profile_id)
    try:
        with db() as c:
            cid=u["company_id"]
            c.execute("SELECT id FROM companies WHERE id=%s FOR UPDATE",(cid,))
            if profile_id not in available_profiles(c,cid):raise HTTPException(404,"Perfil inexistente")
            unique_profile_name(c,cid,data.name,profile_id)
            if profile_id in BUILTINS:
                c.execute("INSERT INTO standard_profile_settings(company_id,profile_id,name,base_role,modules) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(company_id,profile_id) DO UPDATE SET name=excluded.name,base_role=excluded.base_role,modules=excluded.modules",(cid,profile_id,data.name.strip(),data.base_role,modules))
            else:
                c.execute("UPDATE custom_profiles SET name=%s,base_role=%s,modules=%s WHERE company_id=%s AND id=%s",(data.name.strip(),data.base_role,modules,cid,int(profile_id.split(":")[1])))
        return {"ok":True}
    except psycopg.errors.UniqueViolation:raise HTTPException(409,"Nome de perfil já cadastrado")

@app.get("/api/company")
def read_company(u=Depends(admin)):
    from fastapi.responses import JSONResponse
    with db() as c:
        row=c.execute("SELECT * FROM companies WHERE id=%s",(u["company_id"],)).fetchone()
    return JSONResponse(row,headers={"Cache-Control":"no-store"})

@app.patch("/api/company")
def company(data:Company,u=Depends(admin)):
    import base64,io
    from PIL import Image
    values={k:v.strip() for k,v in data.model_dump(exclude_none=True).items()}
    if len(values["name"])<2:raise HTTPException(422,"Nome inválido")
    if values.get("state"):values["state"]=values["state"].upper()
    if values.get("logo"):
        try:
            raw=base64.b64decode(values["logo"].split(",",1)[1],validate=True)
            with Image.open(io.BytesIO(raw)) as im:
                if im.format not in ("PNG","JPEG") or max(im.size)>3000 or len(raw)>300000:raise ValueError()
                im.thumbnail((600,250))
                out=io.BytesIO();im.convert("RGBA").save(out,format="PNG")
                if len(out.getvalue())>300000:raise ValueError()
                values["logo"]="data:image/png;base64,"+base64.b64encode(out.getvalue()).decode()
        except (ValueError,OSError,IndexError,Image.DecompressionBombError):raise HTTPException(422,"Logomarca inválida: use PNG ou JPG de até 300 KB")
    with db() as c:
        assignments=",".join(k+"=%s" for k in values)
        saved=c.execute(f"UPDATE companies SET {assignments} WHERE id=%s RETURNING id,logo",(*values.values(),u["company_id"])).fetchone()
        if not saved:raise HTTPException(404,"Empresa inexistente")
        c.commit()
    return {"ok":True,"logo_saved":bool(saved["logo"])}

from pydantic import ConfigDict
from typing import Annotated
Short = Annotated[str, Field(max_length=160)]
Required = Annotated[str, Field(min_length=1,max_length=160)]
class Record(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
class Customer(Record):
    name: Required
    kind: Literal["PF","PJ"]
    document: Short = ""
    email: Short = ""
    phone: Short = ""
    trade_name: str = Field(default="",max_length=160)
    state_registration: str = Field(default="",max_length=160)
    municipal_registration: str = Field(default="",max_length=160)
    contact_name: str = Field(default="",max_length=160)
    alternate_phone: str = Field(default="",max_length=160)
    billing_email: str = Field(default="",max_length=160)
    postal_code: str = Field(default="",max_length=20)
    street: str = Field(default="",max_length=240)
    street_number: str = Field(default="",max_length=30)
    complement: str = Field(default="",max_length=160)
    district: str = Field(default="",max_length=160)
    city: str = Field(default="",max_length=160)
    state: str = Field(default="",max_length=2)
    notes: str = Field(default="",max_length=2000)
class Site(Record):
    customer_id: int = Field(gt=0)
    name: Required
    address: Annotated[str, Field(min_length=1,max_length=500)]
class Equipment(Record):
    site_id: int | None = Field(default=None,gt=0)
    customer_id: int | None = Field(default=None,gt=0)
    name: Required
    kind: Required
    brand: Short = ""
    model: Short = ""
    serial: Short = ""
    location: Short = ""
class Catalog(Record):
    category: Literal["equipment","brand","service"]
    name: Required

def operational(u=Depends(current)):
    if u["role"] not in ("admin","supervisor"):
        raise HTTPException(403,"Acesso restrito")
    return u

models={"customers":Customer,"sites":Site,"equipment":Equipment,"catalog":Catalog}
defaults=["Câmera CFTV","Alarme","DVR / NVR","Sensor","Controle de acesso","Interfone","Rede","Fonte / nobreak","Outros"]
def seed(c,company_id):
    for name in defaults:
        c.execute("INSERT INTO catalog(company_id,category,name) VALUES(%s,'equipment',%s) ON CONFLICT DO NOTHING",(company_id,name))
def table(resource):
    if resource in ("sites","catalog") or resource not in models:
        raise HTTPException(404,"Cadastro inexistente")
    return resource
def validated(resource,data):
    from pydantic import ValidationError
    try:
        return models[resource].model_validate(data).model_dump()
    except ValidationError:
        raise HTTPException(422,"Verifique os campos obrigatórios e seus limites")
def check_refs(c,resource,values,cid,record_id=None):
    if resource=="equipment":
        from app.workflow import resolve_customer_site
        customer_id=values.pop("customer_id",None)
        old=None
        if record_id is not None:
            old=c.execute("SELECT e.site_id,s.customer_id FROM equipment e JOIN sites s ON s.id=e.site_id AND s.company_id=e.company_id WHERE e.company_id=%s AND e.id=%s FOR UPDATE OF e",(cid,record_id)).fetchone()
            if not old:raise HTTPException(404,"Equipamento inexistente")
        if values.get("site_id") is not None:
            site=c.execute("SELECT customer_id FROM sites WHERE company_id=%s AND id=%s",(cid,values["site_id"])).fetchone()
            if not site or (customer_id is not None and site["customer_id"]!=customer_id):raise HTTPException(422,"Vínculo de cliente inválido")
            customer_id=site["customer_id"]
        elif customer_id is not None:
            values["site_id"]=old["site_id"] if old and old["customer_id"]==customer_id else resolve_customer_site(c,cid,customer_id)[0]
        else:raise HTTPException(422,"Informe o cliente do equipamento")
        if old and old["site_id"]!=values["site_id"] and c.execute("SELECT 1 FROM work_orders WHERE equipment_id=%s UNION ALL SELECT 1 FROM contracts WHERE equipment_id=%s LIMIT 1",(record_id,record_id)).fetchone():
            raise HTTPException(409,"Equipamento vinculado a OS ou contrato; não é possível transferir seu cliente")

    ref={"sites":("customers","customer_id"),"equipment":("sites","site_id")}.get(resource)
    if ref and not c.execute(f"SELECT id FROM {ref[0]} WHERE company_id=%s AND id=%s",(cid,values[ref[1]])).fetchone():
        raise HTTPException(422,"Vínculo inválido")
    if resource=="equipment":
        seed(c,cid)
        if not c.execute("SELECT id FROM catalog WHERE company_id=%s AND category='equipment' AND name=%s",(cid,values["kind"])).fetchone():
            raise HTTPException(422,"Tipo de equipamento inválido")
@app.get("/api/dashboard/overview")
def overview(u=Depends(current)):
    if u["role"]=="operator":raise HTTPException(403,"Visão geral indisponível para o Operador")
    from app.workflow import listing
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from decimal import Decimal
    from collections import Counter
    tz=ZoneInfo("America/Sao_Paulo")
    now=datetime.now(tz);today=now.date()
    role=u["role"]
    operational=access(u,"orders") or access(u,"agenda")
    financial=role in ("admin","finance") and access(u,"finance")
    with db() as c:
        rows=listing(c,u) if operational or financial else []
        calendar_rows=listing(c,{**u,"role":"operator"}) if role=="finance" and access(u,"agenda") else rows
        forecast=c.execute("""SELECT COALESCE(sum(CASE WHEN b.order_id IS NOT NULL THEN b.amount-b.discount ELSE q.labor+q.materials-q.discount END),0) AS total FROM work_orders w LEFT JOIN billing b ON b.order_id=w.id LEFT JOIN quotes q ON q.order_id=w.id AND q.status=\'approved\' WHERE w.company_id=%s AND w.status<>\'paid\'""",(u["company_id"],)).fetchone()["total"] if financial else None
        quote_count=c.execute("SELECT count(*) AS total FROM work_orders w JOIN quotes q ON q.order_id=w.id WHERE w.company_id=%s AND w.status<>'paid'",(u["company_id"],)).fetchone()["total"] if financial else None
        records={t:c.execute(f"SELECT count(*) AS total FROM {t} WHERE company_id=%s",(u["company_id"],)).fetchone()["total"] for t in ("customers","equipment") if role=="admin" and access(u,t)}
    def day(r,key):return r[key].astimezone(tz).date() if r.get(key) else None
    def safe_row(r):
        return {k:r.get(k) for k in ("id","title","customer","service_address","equipment","technician","priority","status","scheduled_at","kind")}
    active=[r for r in rows if r["status"] in ("open","assigned","in_progress")]
    agenda=sorted([r for r in active if r.get("scheduled_at")],key=lambda r:r["scheduled_at"])
    due=[r for r in agenda if r["scheduled_at"]<now]
    today_rows=[r for r in agenda if day(r,"scheduled_at")==today]
    queue=sorted([r for r in active if r["status"] in ("open","assigned","in_progress")],key=lambda r:(0 if r["priority"]=="urgente" else 1 if r["priority"]=="alta" else 2,r["scheduled_at"] is None,r["scheduled_at"] or now,r["id"]))
    scope_rows=rows if operational else []
    counts=dict(Counter(r["status"] for r in scope_rows))
    result={"role":role,"operational":operational,"financial":financial,"records":records,"counts":counts,
        "today":len(today_rows) if operational else None,"overdue":len(due) if operational else None,
        "urgent":sum(r["priority"] in ("urgente","alta") for r in active) if operational else None,
        "completed":sum(r["status"] in ("finance","billed","paid") for r in scope_rows),
        "agenda":[safe_row(r) for r in today_rows[:12]] if operational else [],
        "calendar":[safe_row(r) for r in calendar_rows if r["status"] in ("open","assigned","in_progress","review") and r.get("scheduled_at")] if operational else [],
        "installations":sum(r["kind"]=="instalacao" and r["status"] in ("open","assigned","in_progress") and r.get("scheduled_at") is not None and r["scheduled_at"]>=now for r in calendar_rows) if operational else None,
        "queue":[safe_row(r) for r in queue[:12]] if operational else [],
        "review":[safe_row(r) for r in rows if r["status"]=="review"][:12] if operational and role in ("admin","supervisor") else [],
        "technicians":sorted([{"name":k,"count":v} for k,v in Counter(r["technician"] for r in active if r.get("technician")).items()],key=lambda x:(-x["count"],x["name"])) if operational and role in ("admin","supervisor") else []}
    if role in ("admin","supervisor","operator","technician") and operational:
        result["active_by_kind"]={kind:sum(r["kind"]==kind for r in active) for kind in ("instalacao","corretiva","preventiva","vistoria")}
    if financial:
        def net(r):return (r.get("amount") or Decimal(0))-(r.get("discount") or Decimal(0))
        billed=[r for r in rows if r["status"]=="billed"]
        paid=[r for r in rows if r["status"]=="paid"]
        overdue=[r for r in billed if r.get("due_date") and r["due_date"]<today]
        outstanding=sorted([r for r in rows if r["status"] in ("finance","billed")],key=lambda r:(r.get("due_date") or today,r["id"]))
        result["finance"]={"forecast":forecast,"quote_count":quote_count,"pending":sum(r["status"]=="finance" for r in rows),"billed":len(billed),"overdue_count":len(overdue),"receivable":sum((net(r) for r in billed),Decimal(0)),"overdue":sum((net(r) for r in overdue),Decimal(0)),"received_month":sum((net(r) for r in paid if day(r,"paid_at") and day(r,"paid_at").replace(day=1)==today.replace(day=1)),Decimal(0)),"rows":[{**safe_row(r),"amount":net(r) if r.get("amount") is not None else None,"due_date":r.get("due_date")} for r in outstanding[:12]]}
    return result

@app.get("/api/dashboard")
def dashboard(u=Depends(current)):
    if u["role"]=="operator":raise HTTPException(403,"Visão geral indisponível para o Operador")
    with db() as c:
        return {t:c.execute(f"SELECT count(*) AS total FROM {t} WHERE company_id=%s",(u["company_id"],)).fetchone()["total"] for t in ("customers","equipment") if access(u,t)}

@app.get("/api/equipment/options")
def equipment_options(u=Depends(current)):
    if not access(u,"equipment"):raise HTTPException(403,"Acesso restrito")
    with db() as c:
        seed(c,u["company_id"])
        return c.execute("SELECT id,category,name FROM catalog WHERE company_id=%s AND category IN ('equipment','brand') ORDER BY category,name",(u["company_id"],)).fetchall()

@app.get("/api/records/{resource}")
def records(resource:str,u=Depends(current)):
    t=table(resource)
    with db() as c:
        if t=="catalog": seed(c,u["company_id"])
        if t=="equipment":return c.execute("SELECT e.*,s.customer_id FROM equipment e JOIN sites s ON s.id=e.site_id AND s.company_id=e.company_id WHERE e.company_id=%s ORDER BY e.name,e.id",(u["company_id"],)).fetchall()
        return c.execute(f"SELECT * FROM {t} WHERE company_id=%s ORDER BY name,id",(u["company_id"],)).fetchall()
@app.post("/api/records/{resource}",status_code=201)
def create_record(resource:str,data:dict,u=Depends(operational)):
    t=table(resource); values=validated(t,data); cid=u["company_id"]
    if t=="catalog" and u["role"]!="admin": raise HTTPException(403,"Acesso restrito")
    try:
        with db() as c:
            check_refs(c,t,values,cid)
            cols=", ".join(values)
            placeholders=", ".join(["%s"]*(len(values)+1))
            return c.execute(f"INSERT INTO {t}(company_id,{cols}) VALUES({placeholders}) RETURNING *",(cid,*values.values())).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409,"Cadastro duplicado")
@app.put("/api/records/{resource}/{record_id}")
def edit_record(resource:str,record_id:int,data:dict,u=Depends(operational)):
    t=table(resource); values=validated(t,data); cid=u["company_id"]
    if t=="catalog": raise HTTPException(403,"Cadastros auxiliares não podem ser renomeados nesta versão")
    with db() as c:
        check_refs(c,t,values,cid,record_id)
        assignments=", ".join(k+"=%s" for k in values)
        result=c.execute(f"UPDATE {t} SET {assignments} WHERE company_id=%s AND id=%s RETURNING *",(*values.values(),cid,record_id)).fetchone()
        if not result: raise HTTPException(404,"Registro inexistente")
        return result

from app.workflow import router
app.include_router(router)

from app.communications import router as communications_router
app.include_router(communications_router)

from app.operations import router as operations_router
app.include_router(operations_router)

from app.excel_import import router as excel_import_router
app.include_router(excel_import_router)

from app.import_wizard import router as import_wizard_router
app.include_router(import_wizard_router)
