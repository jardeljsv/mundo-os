from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal
from decimal import Decimal
from datetime import datetime, date
import csv, io, re, base64, smtplib, os
from email.message import EmailMessage
from app.main import db,current

router=APIRouter(prefix="/api")
def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS work_orders(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, company_id bigint NOT NULL REFERENCES companies(id),
 customer_id bigint NOT NULL, site_id bigint NOT NULL, equipment_id bigint REFERENCES equipment(id),
 technician_id bigint REFERENCES users(id), title text NOT NULL, description text NOT NULL,
 kind text NOT NULL, priority text NOT NULL, scheduled_at timestamptz, status text NOT NULL DEFAULT 'open',
 solution text, signer text, signature text, signed_at timestamptz, approved_by bigint REFERENCES users(id),
 approved_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(company_id,customer_id) REFERENCES customers(company_id,id),
 FOREIGN KEY(company_id,site_id) REFERENCES sites(company_id,id));
 CREATE TABLE IF NOT EXISTS billing(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, order_id bigint UNIQUE NOT NULL REFERENCES work_orders(id),
 amount numeric(12,2) NOT NULL CHECK(amount>=0), discount numeric(12,2) NOT NULL CHECK(discount>=0 AND discount<=amount),
 due_date date NOT NULL, paid_at timestamptz, payment_method text, notes text NOT NULL DEFAULT '');
 CREATE TABLE IF NOT EXISTS order_events(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, company_id bigint NOT NULL REFERENCES companies(id),
 order_id bigint NOT NULL REFERENCES work_orders(id), actor_id bigint NOT NULL REFERENCES users(id),
 action text NOT NULL, detail text NOT NULL DEFAULT '', created_at timestamptz NOT NULL DEFAULT now());
 CREATE INDEX IF NOT EXISTS wo_company_status ON work_orders(company_id,status);
 CREATE INDEX IF NOT EXISTS event_company_order ON order_events(company_id,order_id);""")
class Input(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
class Order(Input):
    customer_id:int=Field(gt=0)
    site_id:int=Field(gt=0)
    equipment_id:int|None=None
    title:str=Field(min_length=1,max_length=160)
    description:str=Field(min_length=1,max_length=4000)
    kind:Literal["preventiva","corretiva","instalacao","vistoria"]
    priority:Literal["baixa","normal","alta","urgente"]
    scheduled_at:datetime|None=None
class Assign(Input):
    technician_id:int=Field(gt=0)
    scheduled_at:datetime|None=None
class Solution(Input):
    solution:str=Field(min_length=3,max_length=8000)
    signer:str=Field(min_length=2,max_length=160)
    signature:str=Field(min_length=30,max_length=500000)
class Decision(Input):
    approve:bool
    reason:str=Field(default="",max_length=2000)
class Bill(Input):
    amount:Decimal=Field(ge=0,max_digits=12,decimal_places=2)
    discount:Decimal=Field(ge=0,max_digits=12,decimal_places=2)
    due_date:date
    notes:str=Field(default="",max_length=2000)
class Pay(Input):
    method:Literal["pix","dinheiro","cartao","boleto","transferencia","outro"]
class Message(Input):
    channel:Literal["email","whatsapp"]
    message:str=Field(min_length=1,max_length=2000)
def require(u,*roles):
    if u["role"] not in roles: raise HTTPException(403,"Acesso restrito")
def get(c,u,i,lock=False):
    row=c.execute("SELECT * FROM work_orders WHERE company_id=%s AND id=%s"+(" FOR UPDATE" if lock else ""),(u["company_id"],i)).fetchone()
    if not row or (u["role"]=="technician" and row["technician_id"]!=u["id"]): raise HTTPException(404,"OS inexistente")
    if u["role"]=="finance" and row["status"] not in ("finance","billed","paid"): raise HTTPException(404,"OS inexistente")
    return row
def event(c,u,i,action,detail=""):
    c.execute("INSERT INTO order_events(company_id,order_id,actor_id,action,detail) VALUES(%s,%s,%s,%s,%s)",(u["company_id"],i,u["id"],action,detail))
def state(row,*allowed):
    if row["status"] not in allowed: raise HTTPException(409,"Situação incompatível com esta operação")
def transition(c,i,status):
    c.execute("UPDATE work_orders SET status=%s WHERE id=%s",(status,i))
def scope(u):
    if u["role"]=="technician":return " AND w.technician_id=%s",(u["id"],)
    if u["role"]=="finance":return " AND w.status IN ('finance','billed','paid')",()
    return "",()
def listing(c,u):
    where,params=scope(u)
    rows=c.execute("""SELECT w.id,w.title,w.status,w.priority,w.kind,w.scheduled_at,w.created_at,w.technician_id,
    cu.name AS customer,s.name AS site,e.name AS equipment,t.name AS technician,
    b.amount,b.discount,b.due_date,b.paid_at FROM work_orders w JOIN customers cu ON cu.id=w.customer_id
    JOIN sites s ON s.id=w.site_id LEFT JOIN equipment e ON e.id=w.equipment_id LEFT JOIN users t ON t.id=w.technician_id
    LEFT JOIN billing b ON b.order_id=w.id WHERE w.company_id=%s"""+where+" ORDER BY w.id DESC",(u["company_id"],*params)).fetchall()
    if u["role"] not in ("admin","finance"):
        for r in rows:
            for k in ("amount","discount","due_date","paid_at"):r.pop(k,None)
    return rows
@router.get("/orders")
def orders(u=Depends(current)):
    with db() as c:return listing(c,u)
@router.get("/technicians")
def technicians(u=Depends(current)):
    require(u,"admin","supervisor")
    with db() as c:return c.execute("SELECT id,name FROM users WHERE company_id=%s AND role='technician' AND active ORDER BY name",(u["company_id"],)).fetchall()
@router.post("/orders",status_code=201)
def create(d:Order,u=Depends(current)):
    require(u,"admin","supervisor")
    with db() as c:
        if not c.execute("SELECT id FROM sites WHERE company_id=%s AND customer_id=%s AND id=%s",(u["company_id"],d.customer_id,d.site_id)).fetchone():raise HTTPException(422,"Local incompatível")
        if d.equipment_id is not None and not c.execute("SELECT id FROM equipment WHERE company_id=%s AND site_id=%s AND id=%s",(u["company_id"],d.site_id,d.equipment_id)).fetchone():raise HTTPException(422,"Equipamento incompatível")
        v=d.model_dump();cols=",".join(v);p=",".join(["%s"]*(len(v)+1))
        row=c.execute(f"INSERT INTO work_orders(company_id,{cols}) VALUES({p}) RETURNING id",(u["company_id"],*v.values())).fetchone()
        event(c,u,row["id"],"created");return row
@router.get("/orders/{i}")
def detail(i:int,u=Depends(current)):
    with db() as c:
        row=get(c,u,i)
        row["billing"]=c.execute("SELECT * FROM billing WHERE order_id=%s",(i,)).fetchone() if u["role"] in ("admin","finance") else None
        row["events"]=c.execute("SELECT e.action,e.detail,e.created_at,u.name AS actor FROM order_events e JOIN users u ON u.id=e.actor_id WHERE e.order_id=%s AND e.company_id=%s ORDER BY e.id",(i,u["company_id"])).fetchall()
        if u["role"] not in ("admin","finance"):
            for e in row["events"]:
                if e["action"] in ("billed","paid"):e["detail"]=""
        return row
@router.post("/orders/{i}/assign")
def assign(i:int,d:Assign,u=Depends(current)):
    require(u,"admin","supervisor")
    with db() as c:
        row=get(c,u,i,True);state(row,"open","assigned")
        if not c.execute("SELECT id FROM users WHERE company_id=%s AND id=%s AND role='technician' AND active",(u["company_id"],d.technician_id)).fetchone():raise HTTPException(422,"Técnico inválido")
        c.execute("UPDATE work_orders SET technician_id=%s,scheduled_at=COALESCE(%s,scheduled_at),status='assigned' WHERE id=%s",(d.technician_id,d.scheduled_at,i));event(c,u,i,"assigned",str(d.technician_id))
    return {"ok":True}
@router.post("/orders/{i}/start")
def start(i:int,u=Depends(current)):
    require(u,"technician")
    with db() as c:
        row=get(c,u,i,True);state(row,"assigned");transition(c,i,"in_progress");event(c,u,i,"started")
    return {"ok":True}
@router.post("/orders/{i}/solution")
def solution(i:int,d:Solution,u=Depends(current)):
    require(u,"technician")
    if not d.signature.startswith("data:image/png;base64,"):raise HTTPException(422,"Assinatura inválida")
    try:
        b=base64.b64decode(d.signature.split(",",1)[1],validate=True)
        if not b.startswith(b"\x89PNG\r\n\x1a\n") or len(b)>350000:raise ValueError()
    except ValueError:raise HTTPException(422,"Assinatura inválida")
    with db() as c:
        row=get(c,u,i,True);state(row,"in_progress")
        c.execute("UPDATE work_orders SET solution=%s,signer=%s,signature=%s,signed_at=now(),status='review' WHERE id=%s",(d.solution,d.signer,d.signature,i));event(c,u,i,"submitted")
    return {"ok":True}
@router.post("/orders/{i}/decision")
def decision(i:int,d:Decision,u=Depends(current)):
    require(u,"admin","supervisor")
    if not d.approve and not d.reason:raise HTTPException(422,"Informe o motivo da devolução")
    with db() as c:
        row=get(c,u,i,True);state(row,"review")
        if d.approve:
            c.execute("UPDATE work_orders SET status='finance',approved_by=%s,approved_at=now() WHERE id=%s",(u["id"],i))
        else:
            c.execute("UPDATE work_orders SET status='in_progress',signature=NULL,signer=NULL,signed_at=NULL WHERE id=%s",(i,))
        event(c,u,i,"approved" if d.approve else "returned",d.reason)
    return {"ok":True}
@router.post("/orders/{i}/bill")
def bill(i:int,d:Bill,u=Depends(current)):
    require(u,"admin","finance")
    if d.discount>d.amount:raise HTTPException(422,"Desconto superior ao valor")
    with db() as c:
        row=get(c,u,i,True);state(row,"finance","billed")
        c.execute("""INSERT INTO billing(order_id,amount,discount,due_date,notes) VALUES(%s,%s,%s,%s,%s)
        ON CONFLICT(order_id) DO UPDATE SET amount=excluded.amount,discount=excluded.discount,due_date=excluded.due_date,notes=excluded.notes""",(i,d.amount,d.discount,d.due_date,d.notes))
        transition(c,i,"billed");event(c,u,i,"billed",f"Valor {d.amount}; desconto {d.discount}")
    return {"ok":True}
@router.post("/orders/{i}/pay")
def pay(i:int,d:Pay,u=Depends(current)):
    require(u,"admin","finance")
    with db() as c:
        row=get(c,u,i,True);state(row,"billed")
        c.execute("UPDATE billing SET paid_at=now(),payment_method=%s WHERE order_id=%s",(d.method,i))
        transition(c,i,"paid");event(c,u,i,"paid",d.method)
    return {"ok":True}
@router.post("/orders/{i}/message")
def message(i:int,d:Message,u=Depends(current)):
    require(u,"admin","supervisor","finance")
    with db() as c:
        row=get(c,u,i);customer=c.execute("SELECT email,phone FROM customers WHERE company_id=%s AND id=%s",(u["company_id"],row["customer_id"])).fetchone()
        if d.channel=="whatsapp":
            from urllib.parse import quote
            phone=re.sub(r"\D","",customer["phone"])
            if len(phone) in (10,11):phone="55"+phone
            if not 12<=len(phone)<=15:raise HTTPException(422,"Telefone inválido")
            event(c,u,i,"whatsapp_link","Link preparado; envio manual não confirmado")
            return {"url":"https://wa.me/"+phone+"?text="+quote(d.message)}
        if not os.getenv("SMTP_HOST") or not os.getenv("SMTP_FROM"):raise HTTPException(503,"SMTP não configurado")
        if not customer["email"] or "\n" in customer["email"] or "\r" in customer["email"]:raise HTTPException(422,"E-mail inválido")
        m=EmailMessage();m["From"]=os.environ["SMTP_FROM"];m["To"]=customer["email"];m["Subject"]=f"Mundo OS #{i}";m.set_content(d.message)
        try:
            with smtplib.SMTP(os.environ["SMTP_HOST"],int(os.getenv("SMTP_PORT","587")),timeout=10) as smtp:
                smtp.starttls()
                if os.getenv("SMTP_USER"):smtp.login(os.environ["SMTP_USER"],os.environ["SMTP_PASSWORD"])
                smtp.send_message(m)
        except (OSError,smtplib.SMTPException):raise HTTPException(502,"Falha ao enviar e-mail")
        event(c,u,i,"email_sent")
    return {"ok":True}
@router.get("/reports")
def reports(u=Depends(current)):
    with db() as c:
        rows=listing(c,u)
        counts={}
        for r in rows:counts[r["status"]]=counts.get(r["status"],0)+1
        money=u["role"] in ("admin","finance")
        return {"counts":counts,"receivable":sum((r["amount"]-r["discount"] for r in rows if r["status"]=="billed"),Decimal(0)) if money else None,"received":sum((r["amount"]-r["discount"] for r in rows if r["status"]=="paid"),Decimal(0)) if money else None}
@router.get("/reports/csv")
def export(u=Depends(current)):
    with db() as c:rows=listing(c,u)
    out=io.StringIO();w=csv.writer(out,delimiter=";");w.writerow(["OS","Título","Cliente","Local","Status","Técnico","Prioridade","Agendamento"])
    def safe(v):
        s=str(v if v is not None else "")
        return "'"+s if s.startswith(("=","+","-","@","\t","\r")) else s
    for r in rows:w.writerow([safe(r[k]) for k in ("id","title","customer","site","status","technician","priority","scheduled_at")])
    return StreamingResponse(iter(["\ufeff"+out.getvalue()]),media_type="text/csv",headers={"Content-Disposition":"attachment; filename=mundo-os.csv"})
@router.get("/audit")
def audit(u=Depends(current)):
    require(u,"admin","supervisor")
    with db() as c:
        rows=c.execute("SELECT e.order_id,e.action,e.detail,e.created_at,u.name AS actor FROM order_events e JOIN users u ON u.id=e.actor_id WHERE e.company_id=%s ORDER BY e.id DESC LIMIT 500",(u["company_id"],)).fetchall()
        if u["role"]!="admin":
            for e in rows:
                if e["action"] in ("billed","paid"):e["detail"]=""
        return rows
