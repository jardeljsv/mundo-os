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
 ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS technician_signature text;
 ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS technician_signed_at timestamptz;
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
    technician_signature:str=Field(min_length=30,max_length=500000)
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
    rows=c.execute("""SELECT w.id,w.title,w.status,w.priority,w.kind,w.scheduled_at,w.created_at,w.technician_id,w.request_source,w.requester_name,w.requested_equipment_type,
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
        row=get(c,u,i,True);state(row,"assigned");c.execute("UPDATE work_orders SET status='in_progress',started_at=now(),finished_at=NULL WHERE id=%s",(i,));event(c,u,i,"started")
    return {"ok":True}
def validate_signature(value):
    from PIL import Image
    try:
        if not value.startswith("data:image/png;base64,"):raise ValueError()
        raw=base64.b64decode(value.split(",",1)[1],validate=True)
        if len(raw)>350000:raise ValueError()
        with Image.open(io.BytesIO(raw)) as image:
            if image.format!="PNG" or image.width>2000 or image.height>1000:raise ValueError()
            rgba=image.convert("RGBA")
            from PIL import ImageChops
            bg=Image.new("RGBA",rgba.size,"white")
            bg.alpha_composite(rgba)
            if not ImageChops.difference(bg.convert("RGB"),Image.new("RGB",rgba.size,"white")).getbbox():raise ValueError()
    except (ValueError,OSError,Image.DecompressionBombError):
        raise HTTPException(422,"Assinatura inválida ou vazia")

@router.post("/orders/{i}/solution")
def solution(i:int,d:Solution,u=Depends(current)):
    require(u,"technician")
    validate_signature(d.signature)
    validate_signature(d.technician_signature)
    with db() as c:
        row=get(c,u,i,True);state(row,"in_progress")
        c.execute("UPDATE work_orders SET solution=%s,signer=%s,signature=%s,signed_at=now(),technician_signature=%s,technician_signed_at=now(),finished_at=now(),status='review' WHERE id=%s",(d.solution,d.signer,d.signature,d.technician_signature,i));event(c,u,i,"submitted")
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
            c.execute("UPDATE work_orders SET status='in_progress',signature=NULL,signer=NULL,signed_at=NULL,technician_signature=NULL,technician_signed_at=NULL WHERE id=%s",(i,))
        event(c,u,i,"approved" if d.approve else "returned",d.reason)
    return {"ok":True}
@router.post("/orders/{i}/bill")
def bill(i:int,d:Bill,u=Depends(current)):
    require(u,"admin","finance")
    if d.discount>d.amount:raise HTTPException(422,"Desconto superior ao valor")
    with db() as c:
        row=get(c,u,i,True);state(row,"finance","billed")
        q=c.execute("SELECT * FROM quotes WHERE order_id=%s",(i,)).fetchone()
        if q and (q["status"]!="approved" or d.amount!=q["labor"]+q["materials"] or d.discount!=q["discount"]):raise HTTPException(422,"Cobrança deve corresponder ao orçamento aprovado")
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
        from app.communications import settings,smtp_send,whatsapp_send
        s=settings(c,u["company_id"])
        if d.channel=="whatsapp":
            result=whatsapp_send(s,customer["phone"],d.message)
            event(c,u,i,"whatsapp_link" if result.get("manual") else "whatsapp_accepted","Envio manual não confirmado" if result.get("manual") else "Aceito pela API; entrega não confirmada")
            return result
        smtp_send(s,customer["email"],f"Mundo OS #{i}",d.message)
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

@router.get("/orders/{i}/pdf")
def order_pdf(i:int,u=Depends(current)):
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, Table, TableStyle
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from xml.sax.saxutils import escape
    from zoneinfo import ZoneInfo
    with db() as c:
        row=get(c,u,i)
        info=c.execute("""SELECT co.name AS company,co.legal_name,co.tax_id,co.state_registration,co.municipal_registration,co.phone,co.email,co.website,co.postal_code,co.street,co.street_number,co.complement,co.district,co.city,co.state,co.logo,cu.name AS customer,cu.document AS customer_document,cu.phone AS customer_phone,cu.email AS customer_email,cu.contact_name AS customer_contact,s.name AS site,s.address,
        e.name AS equipment,t.name AS technician,ap.name AS supervisor FROM work_orders w
        JOIN companies co ON co.id=w.company_id JOIN customers cu ON cu.id=w.customer_id
        JOIN sites s ON s.id=w.site_id LEFT JOIN equipment e ON e.id=w.equipment_id
        LEFT JOIN users t ON t.id=w.technician_id LEFT JOIN users ap ON ap.id=w.approved_by
        WHERE w.id=%s AND w.company_id=%s""",(i,u["company_id"])).fetchone()
    out=io.BytesIO()
    doc=SimpleDocTemplate(out,pagesize=A4,rightMargin=42,leftMargin=42,topMargin=42,bottomMargin=42)
    styles=getSampleStyleSheet()
    styles["Title"].textColor=colors.HexColor("#102638")
    styles["Heading2"].textColor=colors.HexColor("#087e76")
    def txt(v):return escape(str(v if v is not None else "Não informado")).replace("\n","<br/>")
    def datefmt(v):return v.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M") if v else "Não registrado"
    status={"open":"Aberta","assigned":"Distribuída","in_progress":"Em atendimento","review":"Aguardando aprovação","finance":"Aprovada - financeiro","billed":"A receber","paid":"Recebida"}
    story=[]
    if info["logo"]:
        img=Image(io.BytesIO(base64.b64decode(info["logo"].split(",",1)[1])));img._restrictSize(160,65);img.hAlign="LEFT";story.append(img)
    story.append(Paragraph(txt(info["company"]),styles["Title"]))
    for label,key in [("Razão social","legal_name"),("CNPJ/CPF","tax_id"),("Inscrição estadual","state_registration"),("Inscrição municipal","municipal_registration"),("Telefone","phone"),("E-mail","email"),("Site","website")]:
        if info[key]:story.append(Paragraph("<b>"+label+":</b> "+txt(info[key]),styles["Normal"]))
    address=", ".join(info[k] for k in ("street","street_number","complement","district","city","state","postal_code") if info[k])
    if address:story.append(Paragraph("<b>Endereço:</b> "+txt(address),styles["Normal"]))
    story.extend([Spacer(1,12),Paragraph("Ordem de serviço #"+str(i),styles["Heading2"]),Paragraph("Situação: "+txt(status.get(row["status"],row["status"])),styles["Normal"]),Spacer(1,12)])
    for label,value in [("Cliente",info["customer"]),("CPF/CNPJ do cliente",info["customer_document"] or None),("Contato do cliente",info["customer_contact"] or None),("Telefone do cliente",info["customer_phone"] or None),("E-mail do cliente",info["customer_email"] or None),("Local",info["site"]),("Endereço",info["address"]),("Equipamento",info["equipment"] or row.get("requested_equipment_type") or None),("Técnico",info["technician"]),("Abertura",datefmt(row["created_at"])),("Agendamento",datefmt(row["scheduled_at"])),("Tipo",row["kind"]),("Prioridade",row["priority"])]:
        story.append(Paragraph("<b>"+label+":</b> "+txt(value),styles["Normal"]))
    for label,value in [("Serviço solicitado",row["title"]),("Descrição",row["description"]),("Solução técnica",row["solution"])]:
        story.extend([Spacer(1,10),Paragraph(label,styles["Heading2"]),Paragraph(txt(value),styles["BodyText"])])
    story.extend([Spacer(1,12),Paragraph("Assinaturas",styles["Heading2"])])
    for label,name,signature,at in [("Técnico responsável",info["technician"],row["technician_signature"],row["technician_signed_at"]),("Cliente responsável",row["signer"],row["signature"],row["signed_at"])]:
        story.append(Paragraph("<b>"+label+":</b> "+txt(name),styles["Normal"]))
        if signature:
            try:
                raw=base64.b64decode(signature.split(",",1)[1],validate=True)
                img=Image(io.BytesIO(raw));img._restrictSize(250,95);img.hAlign="LEFT";story.append(img)
            except (ValueError,OSError,IndexError):story.append(Paragraph("Imagem indisponível",styles["Normal"]))
        else:story.append(Paragraph("Assinatura não registrada",styles["Normal"]))
        story.extend([Paragraph(datefmt(at),styles["Normal"]),Spacer(1,10)])
    story.append(Paragraph("Supervisor: "+txt(info["supervisor"])+" | "+txt(datefmt(row["approved_at"])),styles["Normal"]))
    story.append(Paragraph("Assinaturas manuscritas eletrônicas; não constituem certificação digital.",styles["Normal"]))
    def footer(canvas,doc):
        canvas.setFont("Helvetica",9);canvas.setFillColor(colors.HexColor("#657589"));canvas.drawString(42,24,"Mundo ITSM | Mundo OS");canvas.drawRightString(A4[0]-42,24,str(doc.page))
    doc.build(story,onFirstPage=footer,onLaterPages=footer)
    return StreamingResponse(iter([out.getvalue()]),media_type="application/pdf",headers={"Content-Disposition":f"attachment; filename=OS-{i}.pdf","Cache-Control":"no-store"})
