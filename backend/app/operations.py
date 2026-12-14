import io,base64,secrets,hashlib
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Header
from fastapi.responses import StreamingResponse
from pydantic import BaseModel,Field,ConfigDict
from app.main import db,current,access
from app.workflow import get,require,event,state,listing,resolve_customer_site,customer_address
router=APIRouter(prefix="/api")
def migrate(c):
    c.execute("""
    ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS requested_equipment_type text NOT NULL DEFAULT '';
    ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS request_source text NOT NULL DEFAULT 'internal';
    ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS requester_name text NOT NULL DEFAULT '';
    ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS started_at timestamptz;
    ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS finished_at timestamptz;
    ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS visit_note text NOT NULL DEFAULT '';
    CREATE TABLE IF NOT EXISTS request_attachments(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,order_id bigint NOT NULL REFERENCES work_orders(id),name text NOT NULL,content bytea NOT NULL);
    CREATE TABLE IF NOT EXISTS evidence(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,order_id bigint NOT NULL REFERENCES work_orders(id),kind text NOT NULL,caption text NOT NULL,content bytea NOT NULL,created_at timestamptz DEFAULT now());
    CREATE TABLE IF NOT EXISTS checklist_templates(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,company_id bigint NOT NULL REFERENCES companies(id),kind text NOT NULL,item text NOT NULL,UNIQUE(company_id,kind,item));
    CREATE TABLE IF NOT EXISTS checklist_answers(order_id bigint REFERENCES work_orders(id),template_id bigint REFERENCES checklist_templates(id),answer text NOT NULL,note text NOT NULL,PRIMARY KEY(order_id,template_id));
    CREATE TABLE IF NOT EXISTS inventory(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,company_id bigint REFERENCES companies(id),name text NOT NULL,sku text NOT NULL DEFAULT '',kind text NOT NULL,price numeric(12,2) NOT NULL CHECK(price>=0),quantity numeric(12,2) NOT NULL CHECK(quantity>=0));
    CREATE TABLE IF NOT EXISTS order_materials(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,order_id bigint REFERENCES work_orders(id),product_id bigint REFERENCES inventory(id),name text NOT NULL,quantity numeric(12,2) NOT NULL,unit_price numeric(12,2) NOT NULL);
    CREATE TABLE IF NOT EXISTS quotes(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,company_id bigint REFERENCES companies(id),order_id bigint REFERENCES work_orders(id),labor numeric(12,2) NOT NULL,materials numeric(12,2) NOT NULL,discount numeric(12,2) NOT NULL,status text NOT NULL DEFAULT 'pending',decision_by text,decided_at timestamptz,UNIQUE(order_id));
    CREATE TABLE IF NOT EXISTS contracts(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,company_id bigint REFERENCES companies(id),customer_id bigint REFERENCES customers(id),site_id bigint REFERENCES sites(id),equipment_id bigint REFERENCES equipment(id),name text NOT NULL,starts date NOT NULL,ends date NOT NULL,monthly numeric(12,2) NOT NULL,interval_days int NOT NULL,next_date date NOT NULL,active boolean DEFAULT true);
    CREATE TABLE IF NOT EXISTS contract_runs(contract_id bigint REFERENCES contracts(id),due date,order_id bigint REFERENCES work_orders(id),PRIMARY KEY(contract_id,due));
    CREATE TABLE IF NOT EXISTS warranties(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,order_id bigint REFERENCES work_orders(id),description text NOT NULL,expires date NOT NULL);
    CREATE TABLE IF NOT EXISTS portal_accounts(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,company_id bigint NOT NULL REFERENCES companies(id),customer_id bigint NOT NULL REFERENCES customers(id),name text NOT NULL,email text UNIQUE NOT NULL,password_hash text NOT NULL,active boolean NOT NULL DEFAULT true);
    CREATE TABLE IF NOT EXISTS portal_tokens(token_hash text PRIMARY KEY,company_id bigint REFERENCES companies(id),customer_id bigint REFERENCES customers(id),expires_at timestamptz NOT NULL,created_at timestamptz DEFAULT now());
    """)
class Input(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
class Photo(Input):
    kind:Literal["before","after","other"]
    caption:str=Field(default="",max_length=200)
    content:str=Field(max_length=3000000)
class Template(Input):
    kind:str=Field(min_length=1,max_length=160)
    item:str=Field(min_length=1,max_length=240)
class Answer(Input):
    template_id:int
    answer:Literal["ok","fail","na"]
    note:str=Field(default="",max_length=500)
class Product(Input):
    name:str=Field(min_length=1,max_length=160)
    sku:str=Field(default="",max_length=80)
    kind:Literal["material","labor"]
    price:Decimal=Field(ge=0,max_digits=12,decimal_places=2)
    quantity:Decimal=Field(ge=0,max_digits=12,decimal_places=2)
class Consume(Input):
    product_id:int
    quantity:Decimal=Field(gt=0,max_digits=10,decimal_places=2)
class Quote(Input):
    labor:Decimal=Field(ge=0,max_digits=12,decimal_places=2)
    discount:Decimal=Field(ge=0,max_digits=12,decimal_places=2)
class Decision(Input):
    approve:bool
    customer_name:str=Field(min_length=2,max_length=160)
class Contract(Input):
    customer_id:int
    site_id:int
    equipment_id:int|None=None
    name:str=Field(min_length=1,max_length=160)
    starts:date
    ends:date
    monthly:Decimal=Field(ge=0,max_digits=12,decimal_places=2)
    interval_days:int=Field(ge=1,le=366)
    next_date:date
class Warranty(Input):
    description:str=Field(min_length=1,max_length=500)
    expires:date
class Portal(Input):
    customer_id:int
    days:int=Field(default=30,ge=1,le=90)
class Visit(Input):
    reason:str=Field(min_length=3,max_length=1000)
def manager(u):require(u,"admin","supervisor")
def tech(u):require(u,"technician")
@router.get("/operations/dashboard")
def dashboard(u=Depends(current)):
    with db() as c:
        rows=listing(c,u)
    from datetime import datetime,timezone
    counts={}
    for r in rows:counts[r["status"]]=counts.get(r["status"],0)+1
    overdue=sum(1 for r in rows if r["status"] in ("open","assigned","in_progress") and r["scheduled_at"] and r["scheduled_at"]<datetime.now(timezone.utc))
    return {"counts":counts,"overdue":overdue,"agenda":[r for r in rows if r["scheduled_at"]],"technicians":{n:sum(1 for r in rows if r["technician"]==n and r["status"] in ("assigned","in_progress")) for n in sorted({r["technician"] for r in rows if r["technician"]})}}
@router.get("/operations/catalogs")
def catalogs(u=Depends(current)):
    with db() as c:
        cid=u["company_id"]
        result={"templates":c.execute("SELECT * FROM checklist_templates WHERE company_id=%s ORDER BY kind,item",(cid,)).fetchall(),"inventory":c.execute("SELECT * FROM inventory WHERE company_id=%s ORDER BY name",(cid,)).fetchall()}
        if not (access(u,"orders") or access(u,"finance") or access(u,"checklists")):result["templates"]=[]
        if not (access(u,"orders") or access(u,"finance") or access(u,"inventory")):result["inventory"]=[]
        if u["role"] not in ("admin","finance","supervisor") or (u["role"]=="finance" and not access(u,"finance")):
            for r in result["inventory"]:r.pop("price",None)
        return result
@router.post("/operations/templates")
def template(d:Template,u=Depends(current)):
    manager(u)
    with db() as c:
        c.execute("INSERT INTO checklist_templates(company_id,kind,item) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",(u["company_id"],d.kind,d.item))
    return {"ok":True}
@router.post("/operations/inventory")
def product(d:Product,u=Depends(current)):
    manager(u)
    with db() as c:c.execute("INSERT INTO inventory(company_id,name,sku,kind,price,quantity) VALUES(%s,%s,%s,%s,%s,%s)",(u["company_id"],d.name,d.sku,d.kind,d.price,d.quantity))
    return {"ok":True}
@router.put("/operations/inventory/{i}")
def update_product(i:int,d:Product,u=Depends(current)):
    manager(u)
    with db() as c:
        r=c.execute("UPDATE inventory SET name=%s,sku=%s,kind=%s,price=%s,quantity=%s WHERE company_id=%s AND id=%s RETURNING id",(d.name,d.sku,d.kind,d.price,d.quantity,u["company_id"],i)).fetchone()
        if not r:raise HTTPException(404,"Produto inexistente")
    return {"ok":True}
@router.get("/orders/{i}/operations")
def order_ops(i:int,u=Depends(current)):
    with db() as c:
        row=get(c,u,i)
        templates=c.execute("""SELECT t.id,t.item,a.answer,a.note FROM checklist_templates t LEFT JOIN checklist_answers a ON a.template_id=t.id AND a.order_id=%s WHERE t.company_id=%s AND t.kind IN (%s,'Todos') ORDER BY t.id""",(i,u["company_id"],(c.execute("SELECT kind FROM equipment WHERE id=%s",(row["equipment_id"],)).fetchone() or {}).get("kind",""))).fetchall()
        materials=c.execute("SELECT * FROM order_materials WHERE order_id=%s",(i,)).fetchall()
        quote=c.execute("SELECT * FROM quotes WHERE order_id=%s",(i,)).fetchone() if u["role"] in ("admin","supervisor","finance") and (u["role"]!="finance" or access(u,"finance")) else None
        if u["role"] in ("technician","operator") or (u["role"]=="finance" and not access(u,"finance")):
            for r in materials:r.pop("unit_price",None)
        return {"attachments":attachment_list(c,i),"templates":templates,"materials":materials,"quote":quote,"evidence":c.execute("SELECT id,kind,caption,created_at FROM evidence WHERE order_id=%s ORDER BY id",(i,)).fetchall(),"warranties":c.execute("SELECT * FROM warranties WHERE order_id=%s",(i,)).fetchall(),"started_at":row["started_at"],"finished_at":row["finished_at"],"visit_note":row["visit_note"]}
@router.post("/orders/{i}/evidence")
def photo(i:int,d:Photo,u=Depends(current)):
    tech(u)
    from PIL import Image
    try:
        raw=base64.b64decode(d.content.split(",",1)[1],validate=True)
        if len(raw)>2100000:raise ValueError()
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in ("JPEG","PNG") or im.width*im.height>16000000:raise ValueError()
            im.thumbnail((1600,1600));out=io.BytesIO();im.convert("RGB").save(out,"JPEG",quality=80)
    except (ValueError,OSError,IndexError,Image.DecompressionBombError):raise HTTPException(422,"Imagem inválida")
    with db() as c:
        row=get(c,u,i,True);state(row,"in_progress")
        if c.execute("SELECT count(*) AS n FROM evidence WHERE order_id=%s",(i,)).fetchone()["n"]>=20:raise HTTPException(422,"Limite de 20 fotos")
        c.execute("INSERT INTO evidence(order_id,kind,caption,content) VALUES(%s,%s,%s,%s)",(i,d.kind,d.caption,out.getvalue()));event(c,u,i,"evidence_added",d.kind)
    return {"ok":True}
@router.get("/orders/{i}/evidence/{j}")
def image(i:int,j:int,u=Depends(current)):
    with db() as c:
        get(c,u,i);r=c.execute("SELECT content FROM evidence WHERE id=%s AND order_id=%s",(j,i)).fetchone()
        if not r:raise HTTPException(404,"Imagem inexistente")
    return StreamingResponse(iter([bytes(r["content"])]),media_type="image/jpeg",headers={"Cache-Control":"no-store"})
@router.post("/orders/{i}/checklist")
def answer(i:int,d:Answer,u=Depends(current)):
    tech(u)
    with db() as c:
        row=get(c,u,i,True);state(row,"in_progress")
        kind=(c.execute("SELECT kind FROM equipment WHERE id=%s",(row["equipment_id"],)).fetchone() or {}).get("kind","")
        if not c.execute("SELECT id FROM checklist_templates WHERE company_id=%s AND id=%s AND kind IN (%s,'Todos')",(u["company_id"],d.template_id,kind)).fetchone():raise HTTPException(422,"Item inválido")
        c.execute("INSERT INTO checklist_answers VALUES(%s,%s,%s,%s) ON CONFLICT(order_id,template_id) DO UPDATE SET answer=excluded.answer,note=excluded.note",(i,d.template_id,d.answer,d.note));event(c,u,i,"checklist_answered")
    return {"ok":True}
@router.post("/orders/{i}/materials")
def consume(i:int,d:Consume,u=Depends(current)):
    tech(u)
    with db() as c:
        row=get(c,u,i,True);state(row,"in_progress")
        p=c.execute("SELECT * FROM inventory WHERE id=%s AND company_id=%s FOR UPDATE",(d.product_id,u["company_id"])).fetchone()
        if not p or p["kind"]!="material" or p["quantity"]<d.quantity:raise HTTPException(422,"Material inválido ou estoque insuficiente")
        c.execute("UPDATE inventory SET quantity=quantity-%s WHERE id=%s",(d.quantity,p["id"]))
        c.execute("UPDATE quotes SET status='pending',decision_by=NULL,decided_at=NULL,materials=materials+%s WHERE order_id=%s",(d.quantity*p["price"],i))
        c.execute("INSERT INTO order_materials(order_id,product_id,name,quantity,unit_price) VALUES(%s,%s,%s,%s,%s)",(i,p["id"],p["name"],d.quantity,p["price"]));event(c,u,i,"material_used",p["name"])
    return {"ok":True}
@router.post("/orders/{i}/quote")
def quote(i:int,d:Quote,u=Depends(current)):
    require(u,"admin","supervisor","finance")
    with db() as c:
        row=get(c,u,i,True);state(row,"open","assigned","in_progress","review","finance")
        total=c.execute("SELECT coalesce(sum(quantity*unit_price),0) AS total FROM order_materials WHERE order_id=%s",(i,)).fetchone()["total"].quantize(Decimal(".01"))
        if d.discount>d.labor+total:raise HTTPException(422,"Desconto inválido")
        r=c.execute("INSERT INTO quotes(company_id,order_id,labor,materials,discount) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(order_id) DO UPDATE SET labor=excluded.labor,materials=excluded.materials,discount=excluded.discount,status='pending',decision_by=NULL,decided_at=NULL RETURNING id",(u["company_id"],i,d.labor,total,d.discount)).fetchone();event(c,u,i,"quote_created")
    return r
@router.post("/orders/{i}/quote/decision")
def decide(i:int,d:Decision,u=Depends(current)):
    manager(u)
    with db() as c:
        row=get(c,u,i,True);state(row,"open","assigned","in_progress","review","finance")
        r=c.execute("UPDATE quotes SET status=%s,decision_by=%s,decided_at=now() WHERE order_id=%s AND status='pending' RETURNING id",("approved" if d.approve else "rejected",d.customer_name,i)).fetchone()
        if not r:raise HTTPException(409,"Orçamento não pendente")
        event(c,u,i,"quote_decision","Aceite registrado pelo operador: "+d.customer_name)
    return {"ok":True}
@router.post("/orders/{i}/visit")
def visit(i:int,d:Visit,u=Depends(current)):
    tech(u)
    with db() as c:
        row=get(c,u,i,True);state(row,"in_progress","assigned");c.execute("UPDATE work_orders SET visit_note=%s,status='assigned',scheduled_at=NULL WHERE id=%s",(d.reason,i));event(c,u,i,"visit_unsuccessful",d.reason)
    return {"ok":True}
@router.post("/orders/{i}/warranty")
def warranty(i:int,d:Warranty,u=Depends(current)):
    manager(u)
    with db() as c:
        row=get(c,u,i,True);state(row,"finance","billed","paid");c.execute("INSERT INTO warranties(order_id,description,expires) VALUES(%s,%s,%s)",(i,d.description,d.expires));event(c,u,i,"warranty_added")
    return {"ok":True}
@router.get("/operations/contracts")
def contracts(u=Depends(current)):
    manager(u)
    with db() as c:return c.execute("SELECT k.*,cu.name AS customer,s.name AS site FROM contracts k JOIN customers cu ON cu.id=k.customer_id JOIN sites s ON s.id=k.site_id WHERE k.company_id=%s ORDER BY k.id DESC",(u["company_id"],)).fetchall()
@router.post("/operations/contracts")
def contract(d:Contract,u=Depends(current)):
    manager(u)
    if not d.starts<=d.next_date<=d.ends:raise HTTPException(422,"Datas incompatíveis")
    with db() as c:
        if not c.execute("SELECT id FROM sites WHERE id=%s AND customer_id=%s AND company_id=%s",(d.site_id,d.customer_id,u["company_id"])).fetchone():raise HTTPException(422,"Local inválido")
        if d.equipment_id and not c.execute("SELECT id FROM equipment WHERE id=%s AND site_id=%s AND company_id=%s",(d.equipment_id,d.site_id,u["company_id"])).fetchone():raise HTTPException(422,"Equipamento inválido")
        v=d.model_dump();c.execute("INSERT INTO contracts(company_id,"+",".join(v)+") VALUES("+",".join(["%s"]*(len(v)+1))+")",(u["company_id"],*v.values()))
    return {"ok":True}
def generate():
    with db() as c:
        rows=c.execute("SELECT * FROM contracts WHERE active AND next_date<=CURRENT_DATE AND next_date<=ends ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 100").fetchall()
        for k in rows:
            due=k["next_date"]
            if not c.execute("SELECT 1 FROM contract_runs WHERE contract_id=%s AND due=%s",(k["id"],due)).fetchone():
                r=c.execute("INSERT INTO work_orders(company_id,customer_id,site_id,equipment_id,title,description,kind,priority,scheduled_at) VALUES(%s,%s,%s,%s,%s,%s,'preventiva','normal',%s::date::timestamp AT TIME ZONE 'America/Sao_Paulo') RETURNING id",(k["company_id"],k["customer_id"],k["site_id"],k["equipment_id"],"Preventiva: "+k["name"],"Gerada automaticamente pelo contrato "+str(k["id"]),due)).fetchone()
                c.execute("INSERT INTO contract_runs VALUES(%s,%s,%s)",(k["id"],due,r["id"]))
            c.execute("UPDATE contracts SET next_date=%s WHERE id=%s",(due+timedelta(days=k["interval_days"]),k["id"]))
def digest(t):return hashlib.sha256(t.encode()).hexdigest()
@router.post("/operations/portal")
def portal_create(d:Portal,u=Depends(current)):
    manager(u)
    with db() as c:
        if not c.execute("SELECT id FROM customers WHERE id=%s AND company_id=%s",(d.customer_id,u["company_id"])).fetchone():raise HTTPException(404,"Cliente inexistente")
        token=secrets.token_urlsafe(32)
        c.execute("INSERT INTO portal_tokens(token_hash,company_id,customer_id,expires_at) VALUES(%s,%s,%s,now()+%s*interval '1 day')",(digest(token),u["company_id"],d.customer_id,d.days))
    return {"token":token}
@router.delete("/operations/portal/{customer_id}")
def portal_revoke(customer_id:int,u=Depends(current)):
    manager(u)
    with db() as c:c.execute("DELETE FROM portal_tokens WHERE company_id=%s AND customer_id=%s",(u["company_id"],customer_id))
    return {"ok":True}
class PortalAccount(Input):
    customer_id:int=Field(gt=0)
    name:str=Field(min_length=2,max_length=160)
    email:str=Field(min_length=3,max_length=254)
    password:str=Field(min_length=12,max_length=128)
class PortalLogin(Input):
    email:str=Field(min_length=3,max_length=254)
    password:str=Field(min_length=1,max_length=128)
@router.get("/operations/portal/accounts")
def portal_accounts(u=Depends(current)):
    manager(u)
    with db() as c:return c.execute("SELECT a.id,a.name,a.email,a.active,c.name AS customer FROM portal_accounts a JOIN customers c ON c.id=a.customer_id WHERE a.company_id=%s ORDER BY a.name",(u["company_id"],)).fetchall()
@router.post("/operations/portal/accounts",status_code=201)
def portal_account(d:PortalAccount,u=Depends(current)):
    manager(u)
    from app.main import password_hash
    import psycopg
    email=d.email.lower()
    if "@" not in email:raise HTTPException(422,"E-mail inválido")
    try:
        with db() as c:
            if not c.execute("SELECT id FROM customers WHERE company_id=%s AND id=%s",(u["company_id"],d.customer_id)).fetchone():raise HTTPException(404,"Cliente inexistente")
            return c.execute("INSERT INTO portal_accounts(company_id,customer_id,name,email,password_hash) VALUES(%s,%s,%s,%s,%s) RETURNING id",(u["company_id"],d.customer_id,d.name,email,password_hash(d.password))).fetchone()
    except psycopg.errors.UniqueViolation:raise HTTPException(409,"E-mail já cadastrado no portal")
@router.post("/portal/login")
def portal_login(d:PortalLogin):
    from app.main import verify
    email=d.email.lower();key="portal:"+email
    with db() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",(key,))
        limit=c.execute("SELECT attempts FROM login_limits WHERE email=%s AND until_at>now()",(key,)).fetchone()
        if limit and limit["attempts"]>=5:raise HTTPException(429,"Aguarde 15 minutos")
        a=c.execute("SELECT * FROM portal_accounts WHERE email=%s AND active",(email,)).fetchone()
        if not a or not verify(d.password,a["password_hash"]):
            c.execute("""INSERT INTO login_limits VALUES(%s,1,now()+interval '15 minutes') ON CONFLICT(email) DO UPDATE SET attempts=CASE WHEN login_limits.until_at>now() THEN login_limits.attempts+1 ELSE 1 END,until_at=CASE WHEN login_limits.until_at>now() THEN login_limits.until_at ELSE now()+interval '15 minutes' END""",(key,))
            c.commit();raise HTTPException(401,"Credenciais inválidas")
        c.execute("DELETE FROM login_limits WHERE email=%s",(key,))
        token=secrets.token_urlsafe(32)
        c.execute("INSERT INTO portal_tokens(token_hash,company_id,customer_id,expires_at) VALUES(%s,%s,%s,now()+interval '8 hours')",(digest(token),a["company_id"],a["customer_id"]))
    return {"token":token}
@router.post("/portal/logout")
def portal_logout(authorization:str=Header(default="")):
    if not authorization.startswith("Bearer "):raise HTTPException(401,"Sessão inválida")
    with db() as c:c.execute("DELETE FROM portal_tokens WHERE token_hash=%s",(digest(authorization[7:]),))
    return {"ok":True}

@router.get("/portal")
def portal(authorization:str=Header(default="")):
    if not authorization.startswith("Bearer "):raise HTTPException(401,"Link inválido")
    with db() as c:
        p=c.execute("SELECT * FROM portal_tokens WHERE token_hash=%s AND expires_at>now()",(digest(authorization[7:]),)).fetchone()
        if not p:raise HTTPException(401,"Link expirado ou inválido")
        args=(p["company_id"],p["customer_id"])
        from app.main import seed
        seed(c,p["company_id"])
        types=c.execute("SELECT name FROM catalog WHERE company_id=%s AND category='equipment' ORDER BY name",(p["company_id"],)).fetchall()
        customer=c.execute("SELECT * FROM customers WHERE company_id=%s AND id=%s",args).fetchone()
        return {"equipment_types":[r["name"] for r in types],"customer":{"name":customer["name"],"address":customer_address(customer)},"orders":c.execute("SELECT id,title,status,scheduled_at,(SELECT COALESCE(json_agg(json_build_object('id',a.id,'name',a.name,'size',octet_length(a.content)) ORDER BY a.id),'[]') FROM request_attachments a WHERE a.order_id=work_orders.id) AS attachments,CASE WHEN status IN ('finance','billed','paid') THEN solution ELSE NULL END AS solution FROM work_orders WHERE company_id=%s AND customer_id=%s ORDER BY id DESC",args).fetchall(),"sites":c.execute("SELECT id,name,address FROM sites WHERE company_id=%s AND customer_id=%s ORDER BY name",args).fetchall(),"equipment":c.execute("SELECT e.id,e.name,e.kind,e.model,e.site_id FROM equipment e JOIN sites s ON s.id=e.site_id WHERE e.company_id=%s AND s.customer_id=%s ORDER BY e.name",args).fetchall()}
class RequestAttachment(Input):
    name:str=Field(min_length=1,max_length=180)
    content:str=Field(max_length=2800000)
def attachment_list(c,i):
    return c.execute("SELECT id,name,octet_length(content) AS size FROM request_attachments WHERE order_id=%s ORDER BY id",(i,)).fetchall()
def validate_attachments(items):
    from PIL import Image
    import re
    result=[]
    total=0
    for a in items:
        name=re.sub(r'[^\w. -]','_',a.name).strip(". ")
        try:
            raw=base64.b64decode(a.content,validate=True)
            total+=len(raw)
            if not raw or total>2000000 or not name:raise ValueError()
            ext=name.lower().rsplit(".",1)[-1]
            if ext=="pdf":
                if not raw.startswith(b"%PDF-"):raise ValueError()
            elif ext in ("jpg","jpeg","png"):
                with Image.open(io.BytesIO(raw)) as im:
                    if im.format!=("PNG" if ext=="png" else "JPEG") or im.width*im.height>16000000:raise ValueError()
                    im.verify()
            else:raise ValueError()
            result.append((name,raw))
        except (ValueError,OSError,Image.DecompressionBombError):raise HTTPException(422,"Anexo inválido. Use JPG, PNG ou PDF; máximo de 2 MB no total.")
    return result
def attachment_response(c,i,j):
    from urllib.parse import quote
    r=c.execute("SELECT name,content FROM request_attachments WHERE order_id=%s AND id=%s",(i,j)).fetchone()
    if not r:raise HTTPException(404,"Anexo inexistente")
    return StreamingResponse(iter([bytes(r["content"])]),media_type="application/octet-stream",headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(r["name"],safe=""),"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})
@router.get("/orders/{i}/attachments/{j}")
def internal_attachment(i:int,j:int,u=Depends(current)):
    with db() as c:
        get(c,u,i)
        return attachment_response(c,i,j)
@router.get("/portal/orders/{i}/attachments/{j}")
def portal_attachment(i:int,j:int,authorization:str=Header(default="")):
    if not authorization.startswith("Bearer "):raise HTTPException(401,"Link inválido")
    with db() as c:
        p=c.execute("SELECT * FROM portal_tokens WHERE token_hash=%s AND expires_at>now()",(digest(authorization[7:]),)).fetchone()
        if not p:raise HTTPException(401,"Link inválido")
        if not c.execute("SELECT id FROM work_orders WHERE id=%s AND company_id=%s AND customer_id=%s",(i,p["company_id"],p["customer_id"])).fetchone():raise HTTPException(404,"OS inexistente")
        return attachment_response(c,i,j)
class PortalRequest(Input):
    attachments:list[RequestAttachment]=Field(default_factory=list,max_length=5)
    site_id:int|None=Field(default=None,gt=0)
    new_site_name:str=Field(default="",max_length=160)
    new_site_address:str=Field(default="",max_length=500)
    equipment_type:str=Field(default="",max_length=160)
    equipment_id:int|None=None
    title:str=Field(min_length=3,max_length=160)
    description:str=Field(min_length=5,max_length=4000)
    requester_name:str=Field(min_length=2,max_length=160)
    kind:Literal["corretiva","preventiva","instalacao","vistoria"]="corretiva"

@router.post("/portal/requests",status_code=201)
def portal_request(d:PortalRequest,authorization:str=Header(default="")):
    if not authorization.startswith("Bearer "):raise HTTPException(401,"Link inválido")
    with db() as c:
        p=c.execute("SELECT * FROM portal_tokens WHERE token_hash=%s AND expires_at>now()",(digest(authorization[7:]),)).fetchone()
        if not p:raise HTTPException(401,"Link expirado ou inválido")
        cid,customer=p["company_id"],p["customer_id"]
        c.execute("SELECT id FROM customers WHERE company_id=%s AND id=%s FOR UPDATE",(cid,customer))
        count=c.execute("SELECT count(*) AS n FROM work_orders WHERE company_id=%s AND customer_id=%s AND request_source='portal' AND created_at>now()-interval '24 hours'",(cid,customer)).fetchone()["n"]
        if count>=10:raise HTTPException(429,"Limite diário de solicitações atingido")
        from app.main import seed
        seed(c,cid)
        site_id=d.site_id;service_address=None
        if site_id is None and not d.new_site_name and not d.new_site_address:
            site_id,service_address=resolve_customer_site(c,cid,customer,d.equipment_id)
        elif site_id is None:
            if not d.new_site_name or not d.new_site_address or d.equipment_id is not None:raise HTTPException(422,"Informe o novo local e seu endereço")
            site_id=c.execute("INSERT INTO sites(company_id,customer_id,name,address) VALUES(%s,%s,%s,%s) RETURNING id",(cid,customer,d.new_site_name,d.new_site_address)).fetchone()["id"]
        elif not c.execute("SELECT id FROM sites WHERE company_id=%s AND customer_id=%s AND id=%s",(cid,customer,site_id)).fetchone():raise HTTPException(422,"Local inválido")
        equipment_type=d.equipment_type
        if d.equipment_id is not None:
            asset=c.execute("SELECT kind FROM equipment WHERE company_id=%s AND site_id=%s AND id=%s",(cid,site_id,d.equipment_id)).fetchone()
            if not asset or (equipment_type and asset["kind"]!=equipment_type):raise HTTPException(422,"Equipamento inválido para o tipo ou local")
            equipment_type=asset["kind"]
        if equipment_type and not c.execute("SELECT id FROM catalog WHERE company_id=%s AND category='equipment' AND name=%s",(cid,equipment_type)).fetchone():raise HTTPException(422,"Tipo de equipamento inválido")
        r=c.execute("""INSERT INTO work_orders(company_id,customer_id,site_id,equipment_id,title,description,kind,priority,request_source,requester_name,requested_equipment_type)
        VALUES(%s,%s,%s,%s,%s,%s,%s,'normal','portal',%s,%s) RETURNING id,status""",(cid,customer,site_id,d.equipment_id,d.title,d.description,d.kind,d.requester_name,equipment_type)).fetchone()
        if service_address:c.execute("UPDATE work_orders SET service_address=%s WHERE id=%s",(service_address,r["id"]))
        for name,raw in validate_attachments(d.attachments):
            c.execute("INSERT INTO request_attachments(order_id,name,content) VALUES(%s,%s,%s)",(r["id"],name,raw))
        return r

@router.get("/operations/equipment/{i}/qr")
def qr(i:int,u=Depends(current)):
    import qrcode
    with db() as c:
        if not c.execute("SELECT id FROM equipment WHERE id=%s AND company_id=%s",(i,u["company_id"])).fetchone():raise HTTPException(404,"Equipamento inexistente")
    out=io.BytesIO();qrcode.make("MUNDOOS:EQUIPAMENTO:"+str(i)).save(out,format="PNG")
    return StreamingResponse(iter([out.getvalue()]),media_type="image/png")

@router.get("/operations/equipment/{i}/history")
def equipment_history(i:int,u=Depends(current)):
    with db() as c:
        if not c.execute("SELECT id FROM equipment WHERE id=%s AND company_id=%s",(i,u["company_id"])).fetchone():raise HTTPException(404,"Equipamento inexistente")
        from app.workflow import scope
        where,params=scope(u)
        return c.execute("SELECT w.id,w.title,w.status,w.created_at FROM work_orders w WHERE w.company_id=%s AND w.equipment_id=%s"+where+" ORDER BY w.id DESC",(u["company_id"],i,*params)).fetchall()

@router.get("/portal/orders/{i}/pdf")
def portal_pdf(i:int,authorization:str=Header(default="")):
    if not authorization.startswith("Bearer "):raise HTTPException(401,"Link inválido")
    with db() as c:
        p=c.execute("SELECT * FROM portal_tokens WHERE token_hash=%s AND expires_at>now()",(digest(authorization[7:]),)).fetchone()
        if not p:raise HTTPException(401,"Link inválido")
        if not c.execute("SELECT id FROM work_orders WHERE id=%s AND company_id=%s AND customer_id=%s AND status IN ('finance','billed','paid')",(i,p["company_id"],p["customer_id"])).fetchone():raise HTTPException(404,"Documento indisponível")
    from app.workflow import order_pdf
    return order_pdf(i,{"company_id":p["company_id"],"role":"customer"})
