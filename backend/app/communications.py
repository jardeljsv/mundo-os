import os, re, ssl, smtplib, json, hashlib, base64
from email.message import EmailMessage
from urllib.request import Request, urlopen
from urllib.error import URLError
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Literal
from cryptography.fernet import Fernet, InvalidToken
from app.main import db, admin

router=APIRouter(prefix="/api/communications")
def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS communication_settings(
    company_id bigint PRIMARY KEY REFERENCES companies(id),
    smtp_host text NOT NULL DEFAULT '', smtp_port int NOT NULL DEFAULT 587,
    smtp_security text NOT NULL DEFAULT 'starttls', smtp_user text NOT NULL DEFAULT '',
    smtp_from text NOT NULL DEFAULT '', smtp_secret text NOT NULL DEFAULT '',
    whatsapp_number text NOT NULL DEFAULT '', whatsapp_mode text NOT NULL DEFAULT 'manual',
    whatsapp_phone_id text NOT NULL DEFAULT '', whatsapp_secret text NOT NULL DEFAULT '',
    graph_version text NOT NULL DEFAULT 'v22.0')""")
def cipher():
    key=hashlib.sha256(("mundo-os:communications:"+os.environ["DB_PASSWORD"]).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))
def seal(v):return cipher().encrypt(v.encode()).decode() if v else ""
def unseal(v):
    try:return cipher().decrypt(v.encode()).decode() if v else ""
    except InvalidToken:raise HTTPException(503,"Credencial indisponível; configure novamente")
def settings(c,cid):
    row=c.execute("SELECT * FROM communication_settings WHERE company_id=%s",(cid,)).fetchone()
    return row or dict(smtp_host="",smtp_port=587,smtp_security="starttls",smtp_user="",smtp_from="",smtp_secret="",whatsapp_number="",whatsapp_mode="manual",whatsapp_phone_id="",whatsapp_secret="",graph_version="v22.0")
def public(row):
    return {**{k:v for k,v in row.items() if k not in ("company_id","smtp_secret","whatsapp_secret")},"smtp_password_set":bool(row["smtp_secret"]),"whatsapp_token_set":bool(row["whatsapp_secret"])}
class Settings(BaseModel):
    smtp_host:str=Field(default="",max_length=253)
    smtp_port:Literal[465,587]=587
    smtp_security:Literal["starttls","ssl"]="starttls"
    smtp_user:str=Field(default="",max_length=254)
    smtp_from:str=Field(default="",max_length=254)
    smtp_password:str|None=Field(default=None,max_length=512)
    whatsapp_number:str=Field(default="",max_length=30)
    whatsapp_mode:Literal["manual","cloud"]="manual"
    whatsapp_phone_id:str=Field(default="",max_length=32)
    whatsapp_token:str|None=Field(default=None,max_length=4096)
    graph_version:str=Field(default="v22.0",pattern=r"^v[0-9]{1,3}\.0$")
def number(v):
    n=re.sub(r"\D","",v)
    if len(n) in (10,11):n="55"+n
    if not 12<=len(n)<=15:raise HTTPException(422,"Número de WhatsApp inválido")
    return n
def allowed_host(host):
    allow={h.strip().lower() for h in os.getenv("SMTP_ALLOWED_HOSTS","smtp.hostinger.com,smtp.gmail.com,smtp.office365.com,smtp-mail.outlook.com,smtp.zoho.com,smtp.mailgun.org,smtp.sendgrid.net").split(",")}
    if host.lower() not in allow:raise HTTPException(422,"Servidor SMTP não autorizado na configuração da VPS")
def email_address(v):
    if not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+",v):raise HTTPException(422,"E-mail inválido")
    return v
def smtp_send(s,to,subject,message):
    if not s["smtp_host"] or not s["smtp_from"]:raise HTTPException(503,"SMTP não configurado")
    allowed_host(s["smtp_host"])
    m=EmailMessage();m["From"]=email_address(s["smtp_from"]);m["To"]=email_address(to);m["Subject"]=subject;m.set_content(message)
    try:
        ctx=ssl.create_default_context()
        cls=smtplib.SMTP_SSL if s["smtp_security"]=="ssl" else smtplib.SMTP
        kwargs={"context":ctx} if cls==smtplib.SMTP_SSL else {}
        with cls(s["smtp_host"],s["smtp_port"],timeout=15,**kwargs) as smtp:
            if cls==smtplib.SMTP:smtp.starttls(context=ctx)
            if s["smtp_user"]:smtp.login(s["smtp_user"],unseal(s["smtp_secret"]))
            smtp.send_message(m)
    except (OSError,smtplib.SMTPException):raise HTTPException(502,"Falha SMTP; revise servidor e credenciais")
def graph(s,path,payload=None):
    token=unseal(s["whatsapp_secret"])
    if not token or not re.fullmatch(r"[0-9]{1,32}",s["whatsapp_phone_id"]):raise HTTPException(503,"WhatsApp Cloud não configurado")
    req=Request("https://graph.facebook.com/"+s["graph_version"]+"/"+s["whatsapp_phone_id"]+path,data=json.dumps(payload).encode() if payload is not None else None,headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
    try:
        with urlopen(req,timeout=15) as r:return json.loads(r.read(1000000))
    except (URLError,OSError,ValueError):raise HTTPException(502,"Falha na API do WhatsApp; revise as credenciais e a janela de atendimento")
def whatsapp_send(s,to,message):
    from urllib.parse import quote
    if s["whatsapp_mode"]=="manual":return {"url":"https://wa.me/"+number(to)+"?text="+quote(message),"manual":True}
    info=graph(s,"?fields=display_phone_number")
    if number(info.get("display_phone_number",""))!=number(s["whatsapp_number"]):raise HTTPException(422,"Número configurado não corresponde ao telefone da Meta")
    result=graph(s,"/messages",{"messaging_product":"whatsapp","to":number(to),"type":"text","text":{"body":message}})
    if not result.get("messages"):raise HTTPException(502,"WhatsApp não confirmou aceitação")
    return {"ok":True}
@router.get("")
def read(u=Depends(admin)):
    with db() as c:return public(settings(c,u["company_id"]))
@router.put("")
def save(d:Settings,u=Depends(admin)):
    v=d.model_dump();v["smtp_host"]=v["smtp_host"].strip().lower()
    if v["smtp_host"]:
        allowed_host(v["smtp_host"]);email_address(v["smtp_from"])
        if (v["smtp_port"],v["smtp_security"]) not in ((465,"ssl"),(587,"starttls")):raise HTTPException(422,"Use 465 SSL ou 587 STARTTLS")
    if v["whatsapp_number"]:v["whatsapp_number"]=number(v["whatsapp_number"])
    if v["whatsapp_mode"]=="cloud" and (not v["whatsapp_number"] or not re.fullmatch(r"[0-9]{1,32}",v["whatsapp_phone_id"])):raise HTTPException(422,"Informe número e Phone Number ID")
    with db() as c:
        c.execute("SELECT pg_advisory_xact_lock(%s)",(u["company_id"],))
        old=settings(c,u["company_id"])
        for field,secret in [("smtp_password","smtp_secret"),("whatsapp_token","whatsapp_secret")]:
            value=v.pop(field);v[secret]=seal(value) if value is not None else old[secret]
        if v["whatsapp_mode"]=="cloud" and not v["whatsapp_secret"]:raise HTTPException(422,"Informe o token da Meta")
        cols=",".join(v);marks=",".join(["%s"]*(len(v)+1));updates=",".join(k+"=excluded."+k for k in v)
        row=c.execute(f"INSERT INTO communication_settings(company_id,{cols}) VALUES({marks}) ON CONFLICT(company_id) DO UPDATE SET {updates} RETURNING *",(u["company_id"],*v.values())).fetchone()
    return public(row)
class Test(BaseModel):
    channel:Literal["email","whatsapp"]
    recipient:str=Field(min_length=1,max_length=254)
@router.post("/test")
def test(d:Test,u=Depends(admin)):
    with db() as c:s=settings(c,u["company_id"])
    if d.channel=="email":smtp_send(s,d.recipient,"Mundo OS - teste SMTP","Mensagem de teste de comunicação.");return {"ok":True}
    return whatsapp_send(s,d.recipient,"Mensagem de teste do Mundo OS.")
