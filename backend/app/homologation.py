"""Smoke/E2E via HTTP. Run inside API container; isolated disposable tenants."""
import base64, io, json, secrets, time, sys
from datetime import datetime,date,timedelta,timezone
from decimal import Decimal
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from PIL import Image,ImageDraw
from app.main import db,password_hash

BASE="http://127.0.0.1:8000/api"
RUN=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")+"-"+secrets.token_hex(3)
PASSWORD=secrets.token_urlsafe(24)
results=[]
timings=[]
findings=[]
def finding(name,count,recommendation):
    if count:
        findings.append((name,count,recommendation));print(f"ATENÇÃO | {name}: {count} | {recommendation}",flush=True)
    else:print("OK | "+name+": 0",flush=True)

created_tenants=[]
phase="Inicialização"
def check(name,condition):
    if not condition:raise AssertionError(name)
    results.append(name);print("PASS | "+name,flush=True)
def req(path,token=None,body=None,method=None,expected=200,binary=False):
    global phase
    phase=(method or ("POST" if body is not None else "GET"))+" "+path
    headers={"Accept":"application/json"}
    if token:headers["Authorization"]="Bearer "+token
    if body is not None:headers["Content-Type"]="application/json"
    request=Request(BASE+path,data=json.dumps(body).encode() if body is not None else None,headers=headers,method=method)
    started=time.monotonic()
    try:
        with urlopen(request,timeout=20) as r:status=r.status;raw=r.read();cache=r.headers.get("Cache-Control","")
    except HTTPError as e:status=e.code;raw=e.read();cache=e.headers.get("Cache-Control","")
    elapsed=time.monotonic()-started
    timings.append((phase,elapsed))
    if status!=expected:raise AssertionError(f"{phase}: HTTP {status}, esperado {expected}; "+raw[:400].decode(errors="replace"))
    results.append(phase+" HTTP "+str(status));print("PASS | "+results[-1],flush=True)
    if token and status==200 and not binary and "no-store" not in cache:raise AssertionError(f"{phase}: resposta autenticada sem Cache-Control no-store")
    if binary:return raw
    return json.loads(raw) if raw else None
def create_tenant(suffix):
    email=f"admin-{suffix}-{RUN}@example.invalid".lower()
    with db() as c:
        cid=c.execute("INSERT INTO companies(name) VALUES(%s) RETURNING id",("HML AUTOMATICA "+RUN+" "+suffix,)).fetchone()["id"]
        c.execute("INSERT INTO users(company_id,name,email,password_hash,role) VALUES(%s,%s,%s,%s,'admin')",(cid,"Admin HML",email,password_hash(PASSWORD)))
    created_tenants.append(cid)
    print("Empresa de teste:",cid,flush=True)
    return cid,req("/login",body={"email":email,"password":PASSWORD})["token"]
def image_data(signature=False):
    im=Image.new("RGB",(320,120),"white");d=ImageDraw.Draw(im);d.line([(15,85),(55,22),(75,80),(120,30),(175,75),(260,32)],fill="#183044",width=4)
    b=io.BytesIO();im.save(b,"PNG");return "data:image/png;base64,"+base64.b64encode(b.getvalue()).decode()
def main():
    with urlopen("http://frontend/",timeout=15) as response:
        check("Frontend Nginx responde HTML",response.status==200 and b"<html" in response.read().lower())
    try:
        with urlopen("http://frontend/portal",timeout=15) as response:raise AssertionError("Portal ainda acessível pelo frontend")
    except HTTPError as exc:check("Portal indisponível no Nginx",exc.code==404)
    health=req("/health");check("Versão SerSeguro 1.1.0 e banco",health["version"]=="1.1.0" and health["database"]=="ok" and health.get("edition")=="serseguro")
    req("/me",expected=401)
    cid,a=create_tenant("A");cid2,b=create_tenant("B")
    check("Isolamento das empresas",req("/me",a)["company_id"]==cid and req("/me",b)["company_id"]==cid2)
    req("/company",a,{"name":"HML AUTOMATICA "+RUN,"legal_name":"Empresa fictícia","tax_id":"TESTE","phone":"000000000","email":"hml@example.invalid","city":"Brasília","state":"DF","logo":image_data()},method="PATCH")
    check("Cadastro da empresa",req("/company",a)["legal_name"]=="Empresa fictícia")
    saved_logo=req("/company",a)["logo"]
    check("Logomarca persistida no banco",saved_logo.startswith("data:image/png;base64,"))
    req("/company",a,{"name":"HML AUTOMATICA "+RUN},method="PATCH")
    check("Edição sem logo preserva imagem",req("/company",a)["logo"]==saved_logo)
    roles={}
    for role in ("supervisor","technician","finance","technician"):
        suffix=role+str(len(roles));email=f"{suffix}-{RUN}@example.invalid"
        user=req("/users",a,{"name":"HML "+suffix,"email":email,"password":PASSWORD,"role":role},expected=201)
        roles[suffix]=(user["id"],req("/login",body={"email":email,"password":PASSWORD})["token"])
    supervisor=roles["supervisor0"][1];tid,tech=roles["technician1"];finance=roles["finance2"][1];other=roles["technician3"][1]
    check("Quatro perfis e isolamento",len(req("/users",a))==5 and len(req("/users",b))==1)
    req("/users",tech,expected=403)
    req("/profiles/technician",a,{"name":"Técnico HML","base_role":"technician","modules":["orders"]},method="PUT")
    check("Perfil padrão editado",req("/me",tech)["profile_names"]["technician"]=="Técnico HML")
    req("/reports",tech,expected=403)
    req("/profiles/admin",a,{"name":"Administrador","base_role":"admin","modules":["reports"]},method="PUT",expected=422)
    req("/profiles/technician",a,{"name":"Técnico","base_role":"technician","modules":["orders","agenda","reports","customers","equipment"]},method="PUT")
    req(f"/users/{tid}/profiles",b,{"role":"technician","roles":["technician","supervisor"]},method="PUT",expected=404)
    req(f"/users/{tid}/profiles",tech,{"role":"admin","roles":["admin"]},method="PUT",expected=403)
    req(f"/users/{tid}/profiles",a,{"role":"finance","roles":["technician"]},method="PUT",expected=422)
    req(f"/users/{tid}/profiles",a,{"role":"technician","roles":["technician","supervisor"]},method="PUT")
    check("Perfis atribuídos",set(req("/me",tech)["roles"])=={"technician","supervisor"})
    req("/me/profile",tech,{"role":"admin"},expected=403)
    check("Alternância autorizada",req("/me/profile",tech,{"role":"supervisor"})["role"]=="supervisor")
    check("Perfil ativo permanece na sessão",req("/me",tech)["role"]=="supervisor")
    req("/technicians",tech)
    req("/users",tech,expected=403)
    req(f"/users/{tid}/profiles",a,{"role":"technician","roles":["technician"]},method="PUT")
    check("Revogação imediata de perfil",req("/me",tech)["role"]=="technician")
    req("/me/profile",tech,{"role":"supervisor"},expected=403)
    custom=req("/profiles",a,{"name":"Consulta HML","base_role":"supervisor","modules":["reports"]},expected=201)["id"]
    check("Perfil personalizado cadastrado",any(p["id"]==custom for p in req("/profiles",a)))
    req("/profiles",tech,expected=403)
    req("/profiles",a,{"name":"Escalada inválida","base_role":"supervisor","modules":["users"]},expected=422)
    req(f"/users/{tid}/profiles",a,{"role":custom,"roles":[custom,"technician"]},method="PUT")
    check("Ativa perfil personalizado",req("/me/profile",tech,{"role":custom})["active_profile"]==custom)
    req("/reports",tech)
    req("/records/customers",tech,expected=403)
    req("/orders",tech,expected=403)
    req("/equipment/options",tech,expected=403)
    req("/users",tech,expected=403)
    req("/profiles/"+custom.split(":")[1],b,{"name":"Invasão","base_role":"supervisor","modules":["reports"]},method="PUT",expected=404)
    req("/profiles/"+custom.split(":")[1],a,{"name":"Consulta HML","base_role":"supervisor","modules":["customers"]},method="PUT")
    req("/reports",tech,expected=403)
    req("/records/customers",tech)
    req(f"/users/{tid}/profiles",a,{"role":"technician","roles":["technician"]},method="PUT")
    c=req("/records/customers",a,{"name":"Condomínio fictício "+RUN,"kind":"PJ","document":"TESTE","email":"cliente@example.invalid","phone":"5561000000000","contact_name":"Responsável fictício","city":"Brasília","state":"DF","street":"Rua de teste","notes":"Homologação"},expected=201)
    customer=c["id"]
    req("/records/customers/"+str(customer),a,{"name":c["name"],"kind":"PJ","document":"TESTE","email":"cliente@example.invalid","phone":"5561000000000","contact_name":"Responsável fictício","city":"Brasília","state":"DF","street":"Rua de teste","notes":"Editado durante homologação"},method="PUT")
    check("Cliente editado",req("/records/customers",a)[0]["notes"]=="Editado durante homologação")
    check("Cliente invisível para outra empresa",req("/records/customers",b)==[])
    req("/records/customers",tech,{"name":"Proibido","kind":"PF"},expected=403)
    req("/records/sites",a,expected=404)
    req("/records/sites",a,{"customer_id":customer,"name":"Portaria","address":"Rua fictícia, 10"},expected=404)
    check("Locais removidos dos perfis",all("sites" not in p["modules"] for p in req("/profiles",a)))
    check("Locais removidos dos indicadores","sites" not in req("/dashboard",a))
    req("/records/catalog",a,expected=404)
    req("/records/catalog",a,{"category":"equipment","name":"Proibido"},expected=404)
    # Existing auxiliary records are still usable as equipment options.
    with db() as conn:
        legacy_type=conn.execute("INSERT INTO catalog(company_id,category,name) VALUES(%s,'equipment','Câmera HML') RETURNING id",(cid,)).fetchone()["id"]
        conn.execute("INSERT INTO catalog(company_id,category,name) VALUES(%s,'brand','Fabricante HML')",(cid,))
    req("/records/catalog/"+str(legacy_type),a,{"category":"equipment","name":"Proibido"},method="PUT",expected=404)
    options=req("/equipment/options",a)
    check("Tipos padrão e legados disponíveis no equipamento",{"Câmera CFTV","Câmera HML","Fabricante HML"}<={r["name"] for r in options})
    check("Opções isoladas por empresa",not any(r["name"]=="Câmera HML" for r in req("/equipment/options",b)))
    check("Opções disponíveis ao técnico",any(r["name"]=="Câmera HML" for r in req("/equipment/options",tech)))
    check("Cadastros auxiliares e integração fora dos perfis",all(not {"catalog","integrations"}.intersection(p["modules"]) for p in req("/profiles",a)))
    check("Cadastros auxiliares fora da pesquisa",not any(r["page"]=="catalog" for r in req("/search?q=C%C3%A2mera",a)))
    asset={"customer_id":customer,"name":"Câmera 01","kind":"Câmera HML","brand":"Fabricante HML","model":"TESTE","serial":"HML-01","location":"Portaria"}
    req("/records/equipment",b,asset,expected=422)
    asset_created=req("/records/equipment",a,asset,expected=201)
    equipment,site=asset_created["id"],asset_created["site_id"]
    check("Equipamento vinculado diretamente ao cliente",any(r["id"]==equipment and r["customer_id"]==customer for r in req("/records/equipment",a)))
    req("/records/equipment/"+str(equipment),a,asset,method="PUT")
    check("QR PNG",req(f"/operations/equipment/{equipment}/qr",a,binary=True).startswith(b"\x89PNG"))
    req(f"/operations/equipment/{equipment}/qr",b,expected=404)
    req("/operations/templates",a,{"kind":"Câmera HML","item":"Verificar imagem"},expected=404)
    check("Módulos removidos dos perfis",all(not {"contracts","checklists","portalAdmin"}.intersection(p["modules"]) for p in req("/profiles",a)))
    req("/operations/inventory",a,{"name":"Conector HML","sku":"HML","kind":"material","price":"25.00","quantity":"10"})
    req("/operations/inventory",a,{"name":"Hora técnica HML","kind":"labor","price":"100.00","quantity":"0"})
    cat=req("/operations/catalogs",a);pid=next(r["id"] for r in cat["inventory"] if r["kind"]=="material");check("Checklist fora do catálogo",not cat["templates"])
    req(f"/operations/inventory/{pid}",a,{"name":"Conector HML","sku":"HML","kind":"material","price":"25.00","quantity":"10"},method="PUT")
    req("/operations/inventory",tech,{"name":"Proibido","kind":"material","price":"1","quantity":"1"},expected=403)
    check("Técnico disponível",any(x["id"]==tid for x in req("/technicians",supervisor)))
    order={"customer_id":customer,"site_id":site,"equipment_id":equipment,"title":"Manutenção HML","description":"Teste automatizado","kind":"corretiva","priority":"alta","scheduled_at":(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()}
    req("/orders",b,order,expected=422)
    operator_email=f"operator-{RUN}@example.invalid"
    req("/users",a,{"name":"Operador HML","email":operator_email,"password":PASSWORD,"role":"operator"},expected=201)
    operator=req("/login",body={"email":operator_email,"password":PASSWORD})["token"]
    check("Operador sem financeiro",req("/me",operator)["role"]=="operator" and "finance" not in req("/me",operator)["modules"])
    req("/reports",operator,expected=403)
    queue=req("/queues",supervisor,{"name":"Fila HML","technician_ids":[tid]},expected=201)["id"]
    check("Fila isolada",not req("/queues",b))
    req(f"/queues/{queue}",b,{"name":"Invasão","technician_ids":[]},method="PUT",expected=422)
    order["queue_id"]=queue
    oid=req("/orders",operator,order,expected=201)["id"];path=f"/orders/{oid}"
    req(path+"/assign",operator,{"technician_id":tid},expected=403)
    req(path,operator,{**order,"title":"Manutenção editada HML"},method="PUT",expected=403)
    req(path,supervisor,{**order,"title":"Manutenção editada HML"},method="PUT")
    check("Pesquisa global autorizada",any(x["id"]==oid and x["page"]=="orders" for x in req("/search?q=Manuten",operator)))
    check("Pesquisa não cruza empresas",not req("/search?q=Manuten",b))
    req("/dashboard/overview",operator,expected=403)
    req("/dashboard",operator,expected=403)
    check("Operador acompanha OS sem visão geral",any(x["id"]==oid for x in req("/orders",operator)))
    agenda_row=next(x for x in req("/operations/dashboard",operator)["agenda"] if x["id"]==oid)
    calendar_row=next(x for x in req("/dashboard/overview",a)["calendar"] if x["id"]==oid)
    check("Agenda e calendário entregam cliente, endereço, horário e tipo",all(x["customer"]==c["name"] and x["service_address"] and x["scheduled_at"] and x["kind"]=="corretiva" for x in (agenda_row,calendar_row)))
    req(path+"/assign",supervisor,{"technician_id":roles["technician3"][0]},expected=422)
    req(path,b,expected=404);req(path,other,expected=404)
    req(path+"/assign",supervisor,{"technician_id":tid})
    for who in (a,supervisor,tech):
        overview=req("/dashboard/overview",who)
        check("Indicador corretiva segue escopo",overview["active_by_kind"]["corretiva"]==1)
    check("Outro técnico não recebe OS nos cards",req("/dashboard/overview",other)["active_by_kind"]["corretiva"]==0)
    req("/orders/finance-list",tech,expected=403)
    req("/orders/finance-list",operator,expected=403)
    req("/orders/finance-list",supervisor,expected=403)
    req(path+"/start",tech,{})
    req(path+"/visit",tech,{"reason":"Visita improdutiva simulada"})
    req(path+"/assign",supervisor,{"technician_id":tid,"scheduled_at":order["scheduled_at"]})
    req(path+"/start",tech,{})
    req(path+"/checklist",tech,{"template_id":1,"answer":"ok","note":"Imagem normal"},expected=404)
    req(path+"/evidence",tech,{"kind":"before","caption":"Imagem sintética antes","content":image_data()})
    req(path+"/evidence",tech,{"kind":"after","caption":"Imagem sintética depois","content":image_data()})
    req(path+"/materials",tech,{"product_id":pid,"quantity":"99"},expected=422)
    req(path+"/materials",tech,{"product_id":pid,"quantity":"2"})
    ops=req(path+"/operations",tech);check("Execução sem checklist com duas fotos",not ops["templates"] and len(ops["evidence"])==2)
    check("Valores ocultos do técnico",ops["quote"] is None and all("unit_price" not in x for x in ops["materials"]))
    req(path,supervisor,order,method="PUT",expected=409)
    eid=ops["evidence"][0]["id"]
    check("Evidência JPEG",req(path+f"/evidence/{eid}",tech,binary=True).startswith(b"\xff\xd8"))
    req(path+f"/evidence/{eid}",b,expected=404)
    check("Estoque baixado",Decimal(next(r["quantity"] for r in req("/operations/catalogs",a)["inventory"] if r["id"]==pid))==8)
    req(path+"/quote",supervisor,{"labor":"100.00","discount":"10.00"})
    qrow=next(r for r in req("/orders/finance-list",finance) if r["id"]==oid)
    check("Orçamento pendente aparece sem previsão",qrow["quote_status"]=="pending" and qrow["forecast_amount"] is None)
    check("Financeiro não acessa execução técnica antes da aprovação",not any(r["id"]==oid for r in req("/orders",finance)))
    check("Orçamento não cruza empresas",not req("/orders/finance-list",b))
    req(path+"/quote/decision",supervisor,{"approve":True,"customer_name":"Cliente fictício"})
    check("Previsão inclui orçamento aprovado antes da cobrança",Decimal(next(r["forecast_amount"] for r in req("/orders/finance-list",finance) if r["id"]==oid))==140)
    check("Card orçamento conta OS não recebida",req("/dashboard/overview",finance)["finance"]["quote_count"]==1)
    sig=image_data(True);solution={"solution":"Substituído conector, imagem normal","signer":"Cliente fictício","signature":sig,"technician_signature":sig}
    req(path+"/solution",tech,{**solution,"technician_signature":""},expected=422)
    req(path+"/solution",tech,solution)
    req(path+"/decision",tech,{"approve":True},expected=403)
    req(path+"/decision",supervisor,{"approve":False,"reason":"Revisão simulada"})
    check("Devolução limpa assinaturas",not req(path,tech)["signature"])
    req(path+"/solution",tech,solution)
    req(path+"/decision",supervisor,{"approve":True})
    check("PDF válido",req(path+"/pdf",a,binary=True).startswith(b"%PDF"))
    req(path+"/pdf",b,expected=404)
    req(path+"/warranty",supervisor,{"description":"Garantia fictícia","expires":str(date.today()+timedelta(days=90))})
    bill={"amount":"150.00","discount":"10.00","due_date":str(date.today()+timedelta(days=7)),"notes":"Cobrança fictícia"}
    req(path+"/bill",finance,{**bill,"amount":"151.00"},expected=422)
    check("Previsão financeira pelo orçamento aprovado",Decimal(req("/dashboard/overview",finance)["finance"]["forecast"])==140)
    req(path+"/pay",finance,{"method":"pix"},expected=409)
    req(path+"/bill",finance,bill)
    check("Cobrança não duplica previsão",Decimal(req("/dashboard/overview",finance)["finance"]["forecast"])==140)
    check("Recebimento confirma estado",req(path+"/pay",finance,{"method":"pix"})["status"]=="paid")
    check("Administrador visualiza o mesmo estado",req(path,a)["status"]=="paid" and next(r for r in req("/orders",a) if r["id"]==oid)["status"]=="paid")
    check("Recebimento deixa de compor previsão e card de orçamento",Decimal(req("/dashboard/overview",finance)["finance"]["forecast"])==0 and req("/dashboard/overview",finance)["finance"]["quote_count"]==0)
    with db() as conn:
        paid=conn.execute("SELECT w.status,b.paid_at,b.payment_method FROM work_orders w JOIN billing b ON b.order_id=w.id WHERE w.id=%s AND w.company_id=%s",(oid,cid)).fetchone()
    check("Pagamento realmente persistido",paid["status"]=="paid" and paid["paid_at"] and paid["payment_method"]=="pix")
    check("OS recebida",req(path,finance)["status"]=="paid")
    req(path+"/pay",finance,{"method":"pix"},expected=409)
    check("Histórico do equipamento",any(r["id"]==oid for r in req(f"/operations/equipment/{equipment}/history",a)))
    check("Dashboard",req("/operations/dashboard",a)["counts"]["paid"]==1)
    check("Relatório financeiro",Decimal(req("/reports",finance)["received"])==140)
    check("CSV exportado",b"Manuten" in req("/reports/csv",a,binary=True))
    check("Auditoria",any(r["order_id"]==oid and r["action"]=="paid" for r in req("/audit",a)))
    req("/audit",tech,expected=403)
    # Independent path without a quote; verify all four types and actual financial persistence.
    manual=req("/orders",operator,{**order,"title":"Instalação sem orçamento HML","kind":"instalacao"},expected=201)["id"]
    check("Calendário identifica instalação",any(r["id"]==manual and r["kind"]=="instalacao" for r in req("/dashboard/overview",a)["calendar"]))
    mp=f"/orders/{manual}"
    req(mp+"/assign",supervisor,{"technician_id":tid})
    req(mp+"/start",tech,{})
    req(mp+"/solution",tech,solution)
    req(mp+"/decision",supervisor,{"approve":True})
    req(mp+"/pay",finance,{"method":"pix"},expected=409)
    req(mp+"/bill",finance,{"amount":"80","discount":"5","due_date":str(date.today()+timedelta(days=7))})
    req(mp+"/pay",finance,{"method":"pix"})
    check("Recebimento sem orçamento aprovado é válido quando não existe orçamento",req(mp,a)["status"]=="paid")
    for k in ("preventiva","vistoria"):
        new=req("/orders",operator,{**order,"title":"Tipo "+k+" HML","kind":k},expected=201)["id"]
        req(f"/orders/{new}/assign",supervisor,{"technician_id":tid})
    for who in (a,supervisor,tech):
        dash=req("/dashboard/overview",who)
        check("Cards preventiva e vistoria",dash["active_by_kind"]["preventiva"]==1 and dash["active_by_kind"]["vistoria"]==1)
        check("Calendário identifica preventiva e vistoria",{"preventiva","vistoria"}<={r["kind"] for r in dash["calendar"]})
    check("Cards técnico isolam outros técnicos",all(v==0 for v in req("/dashboard/overview",other)["active_by_kind"].values()))
    # No SMTP/WhatsApp network requests. Save fictional settings then clear SMTP.
    req("/communications",a,{"smtp_host":"smtp.hostinger.com","smtp_port":587,"smtp_security":"starttls","smtp_user":"hml@example.invalid","smtp_from":"hml@example.invalid","smtp_password":"credencial-ficticia","whatsapp_number":"5561000000000","whatsapp_mode":"manual"},method="PUT")
    cfg=req("/communications",a);check("Credencial não exposta",cfg["smtp_password_set"] and "smtp_secret" not in cfg and "smtp_password" not in cfg)
    req("/communications",tech,expected=403)
    req("/communications",a,{"whatsapp_number":"5561000000000","whatsapp_mode":"manual","smtp_password":""},method="PUT")
    check("Link WhatsApp sem envio",req(path+"/message",a,{"channel":"whatsapp","message":"TESTE NÃO ENVIAR"})["url"].startswith("https://wa.me/"))
    check("Teste WhatsApp manual",req("/communications/test",a,{"channel":"whatsapp","recipient":"5561000000000"})["url"].startswith("https://wa.me/"))
    req("/communications/test",a,{"channel":"email","recipient":"hml@example.invalid"},expected=503)
    # Disabled modules: test old access token and persisted historical records with a fictional tenant.
    from app.main import digest
    from app.operations import generate
    old_token=secrets.token_urlsafe(32)
    with db() as conn:
        conn.execute("INSERT INTO portal_tokens(token_hash,company_id,customer_id,expires_at) VALUES(%s,%s,%s,now()+interval '1 hour')",(digest(old_token),cid,customer))
        old_contract=conn.execute("INSERT INTO contracts(company_id,customer_id,site_id,equipment_id,name,starts,ends,monthly,interval_days,next_date) VALUES(%s,%s,%s,%s,'Contrato legado HML',CURRENT_DATE,CURRENT_DATE+365,100,30,CURRENT_DATE) RETURNING id",(cid,customer,site,equipment)).fetchone()["id"]
        old_template=conn.execute("INSERT INTO checklist_templates(company_id,kind,item) VALUES(%s,'Câmera HML','Item legado HML') RETURNING id",(cid,)).fetchone()["id"]
        conn.execute("INSERT INTO checklist_answers(order_id,template_id,answer,note) VALUES(%s,%s,'ok','Histórico HML')",(oid,old_template))
    req("/portal",old_token,expected=404)
    req("/portal/login",body={"email":"hml@example.invalid","password":PASSWORD},expected=404)
    req("/portal/requests",old_token,{},expected=404)
    req(f"/portal/orders/{oid}/pdf",old_token,expected=404)
    req("/operations/portal/accounts",a,expected=404)
    req("/operations/portal",a,{"customer_id":customer,"days":1},expected=404)
    req("/operations/contracts",a,expected=404)
    req("/operations/contracts",a,{},expected=404)
    check("Checklist legado não reaparece",not req(path+"/operations",a)["templates"] and not req("/operations/catalogs",a)["templates"])
    check("Geração automática desativada",generate()==0)
    with db() as conn:
        check("Contrato legado preservado sem OS automática",conn.execute("SELECT active FROM contracts WHERE id=%s",(old_contract,)).fetchone()["active"] and not conn.execute("SELECT 1 FROM contract_runs WHERE contract_id=%s",(old_contract,)).fetchone())
        check("Checklist legado preservado",bool(conn.execute("SELECT 1 FROM checklist_answers WHERE order_id=%s AND template_id=%s",(oid,old_template)).fetchone()))
    adm_dash=req("/dashboard/overview",a)
    tech_dash=req("/dashboard/overview",tech)
    sup_dash=req("/dashboard/overview",supervisor)
    fin_dash=req("/dashboard/overview",finance)
    check("Painel admin financeiro e cadastros",adm_dash["role"]=="admin" and adm_dash["financial"] and adm_dash["records"]["customers"]>=1)
    check("Painel técnico sem dados financeiros ou cadastros globais",tech_dash["role"]=="technician" and not tech_dash["financial"] and "finance" not in tech_dash and tech_dash["records"]=={} and not tech_dash["technicians"])
    check("Painel supervisor sem valores financeiros",sup_dash["role"]=="supervisor" and not sup_dash["financial"] and "finance" not in sup_dash)
    check("Painel financeiro com valores",fin_dash["role"]=="finance" and fin_dash["financial"] and "received_month" in fin_dash["finance"])
    check("Painel isolado por empresa",req("/dashboard/overview",b)["counts"]=={})

    # Even previously enabled machine credentials are blocked, without deleting historical records.
    legacy_api_token="mos_"+secrets.token_urlsafe(40)
    with db() as conn:
        conn.execute("INSERT INTO integration_settings(company_id,enabled) VALUES(%s,true) ON CONFLICT(company_id) DO UPDATE SET enabled=true",(cid,))
        legacy_api_id=conn.execute("INSERT INTO integration_clients(company_id,name,scopes,token_hash,token_prefix,expires_at) VALUES(%s,'Integração legada HML',ARRAY['customers:read','orders:write'],%s,%s,now()+interval '1 hour') RETURNING id",(cid,digest(legacy_api_token),legacy_api_token[:12])).fetchone()["id"]
    req("/integrations",a,expected=404)
    req("/integrations",tech,expected=404)
    req("/integrations",a,{"enabled":True},method="PUT",expected=404)
    req("/integrations/clients",a,{},expected=404)
    req(f"/integrations/clients/{legacy_api_id}/token",a,{"days":1},expected=404)
    req("/integration/v1/customers",legacy_api_token,expected=404)
    req("/integration/v1/orders",legacy_api_token,{},expected=404)
    req("/me",legacy_api_token,expected=401)
    check("API interna permanece disponível",any(r["id"]==oid for r in req("/orders",a)))
    with db() as conn:
        check("Credencial legada preservada mas bloqueada",bool(conn.execute("SELECT 1 FROM integration_clients WHERE id=%s AND token_hash=%s",(legacy_api_id,digest(legacy_api_token))).fetchone()))
    from openpyxl import load_workbook
    def batch_file(resource,entries):
        wb=load_workbook(io.BytesIO(req(f"/records/{resource}/import/template",a,binary=True)))
        ws=wb["Importação"]
        for row in entries:ws.append(row)
        output=io.BytesIO();wb.save(output);wb.close()
        return base64.b64encode(output.getvalue()).decode()
    req("/records/customers/import/template",tech,expected=403)
    customer_import=batch_file("customers",[["Cliente Excel "+RUN,"PJ","00000000000001"]])
    before=len(req("/records/customers",a))
    result=req("/records/customers/import",a,{"content":customer_import,"confirm":False})
    check("Prévia Excel sem gravação",result["valid"]==1 and not result["imported"] and len(req("/records/customers",a))==before)
    check("Importação Excel de cliente",req("/records/customers/import",a,{"content":customer_import,"confirm":True})["imported"]==1)
    duplicate=req("/records/customers/import",a,{"content":customer_import,"confirm":True})
    check("Duplicidade Excel bloqueada",duplicate["imported"]==0 and len(duplicate["errors"])==1)
    invalid=batch_file("customers",[["Cliente válido "+RUN,"PF"],["","PJ"]])
    check("Lote inválido não grava parcialmente",req("/records/customers/import",a,{"content":invalid,"confirm":True})["imported"]==0 and len(req("/records/customers",a))==before+1)
    equipment_import=batch_file("equipment",[[customer,"Equipamento Excel "+RUN,"Câmera HML","","","EXCEL-"+RUN]])
    check("Vínculo externo rejeitado",req("/records/equipment/import",b,{"content":equipment_import,"confirm":True})["imported"]==0)
    check("Importação Excel equipamento",req("/records/equipment/import",a,{"content":equipment_import,"confirm":True})["imported"]==1)
    req("/records/users/import/template",supervisor,expected=403)
    email=f"excel-{RUN}@example.invalid".lower()
    users_import=batch_file("users",[["Usuário Excel",email,PASSWORD,"operator","technician"]])
    count_before=len(req("/users",a))
    check("Prévia de usuários sem gravação",req("/records/users/import",a,{"content":users_import,"confirm":False})["valid"]==1 and len(req("/users",a))==count_before)
    check("Importação Excel de usuário",req("/records/users/import",a,{"content":users_import,"confirm":True})["imported"]==1)
    imported_user=req("/login",body={"email":email,"password":PASSWORD})["token"]
    imported_me=req("/me",imported_user)
    check("Senha e perfis importados",imported_me["role"]=="operator" and "technician" in imported_me["roles"])
    check("E-mail duplicado bloqueado",req("/records/users/import",a,{"content":users_import,"confirm":True})["imported"]==0)
    req("/records/contracts/import/template",a,expected=404)
    req("/records/contracts/import",a,{"content":"","confirm":True},expected=404)
    # Guided import: CSV mapping, references, rollback, duplicate handling and generated credentials.
    def guide(resource,values,**flags):
        return req(f"/records/{resource}/import/guided",a,{"rows":[{"line":i+2,"values":v} for i,v in enumerate(values)],**flags})
    csv_content=base64.b64encode(("Razão social;Tipo pessoa;CPF\nCliente Guiado "+RUN+";Pessoa Física;00123456789").encode()).decode()
    inspected=req("/records/customers/import/inspect",a,{"content":csv_content,"format":"csv"})
    check("CSV mapeia colunas e preserva zeros",inspected["suggestions"]==["name","kind","document"] and inspected["rows"][0]["cells"][2]=="00123456789")
    req("/records/customers/import/inspect",tech,{"content":csv_content,"format":"csv"},expected=403)
    req("/records/customers/import/inspect",a,{"content":"invalid","format":"csv"},expected=422)
    guided_customer={"name":"Cliente Guiado "+RUN,"kind":"Pessoa Física","document":"00123456789"}
    before=len(req("/records/customers",a))
    preview=guide("customers",[guided_customer],confirm=False)
    check("Guiado prévia não grava",preview["valid"]==1 and len(req("/records/customers",a))==before)
    check("Guiado grava cliente",guide("customers",[guided_customer],confirm=True)["imported"]==1)
    check("Guiado ignora duplicidade",guide("customers",[guided_customer],confirm=True,skip_duplicates=True)["skipped"]==1)
    check("Guiado atualiza seletivamente",guide("customers",[{**guided_customer,"phone":"6100000000"}],confirm=True,update_lines=[2])["updated"]==1)
    check("Guiado rejeita lote incompleto",guide("customers",[{"name":"Não gravar "+RUN,"kind":"PF"},{"kind":"PJ"}],confirm=True)["imported"]==0 and len(req("/records/customers",a))==before+1)
    check("Histórico guiado isolado",len(req("/records/customers/import/history",a))>=3 and not req("/records/customers/import/history",b))
    guided_eq={"customer_id":c["name"],"name":"Ativo Guiado "+RUN,"kind":"Câmera HML","serial":"GUIDED-"+RUN}
    check("Equipamento resolve cliente por nome",guide("equipment",[guided_eq],confirm=True)["imported"]==1)
    refs=req("/records/equipment/import/references",b)
    check("Referências não cruzam empresas",all(not refs[k] for k in ("customers","equipment")))
    req("/records/contracts/import/guided",a,{"rows":[],"confirm":True},expected=404)
    guided_email=f"guiado-{RUN}@example.invalid"
    user_input={"name":"Usuário Guiado","email":guided_email,"role":"Técnico"}
    check("Prévia não revela credenciais",not guide("users",[user_input],confirm=False)["credentials"])
    private=guide("users",[user_input],confirm=True)
    check("Senha criada apenas na confirmação",private["imported"]==1 and len(private["credentials"])==1)
    generated_token=req("/login",body={"email":guided_email,"password":private["credentials"][0]["password"]})["token"]
    check("Credenciais geradas funcionam",req("/me",generated_token)["role"]=="technician")
    check("Histórico não expõe credenciais",all("password" not in r and "credentials" not in r for r in req("/records/users/import/history",a)))
    req("/records/users/import/history",supervisor,expected=403)
    req("/logout",generated_token,{})
    # SerSeguro: cadastro direto e endereço sem selecionar unidade.
    quick={"name":"Cliente rápido "+RUN,"kind":"PF","street":"Rua de homologação","street_number":"42","city":"Brasília","state":"DF"}
    req("/orders/customer",tech,quick,expected=403)
    fast=req("/orders/customer",operator,quick,expected=201)
    check("Cadastro rápido aparece na base geral",any(r["id"]==fast["id"] for r in req("/records/customers",a)))
    check("Cadastro rápido isolado",not any(r["id"]==fast["id"] for r in req("/records/customers",b)))
    simple={"customer_id":fast["id"],"description":"Cadastro rápido e endereço automático","kind":"corretiva","priority":"normal"}
    req("/orders",b,simple,expected=422)
    req("/orders",operator,{**simple,"equipment_id":equipment},expected=422)
    req("/orders",operator,{**simple,"description":" "},expected=422)
    fast_order=req("/orders",operator,simple,expected=201)["id"]
    detail_fast=req(f"/orders/{fast_order}",a)
    check("Endereço cadastral automático",detail_fast["customer_id"]==fast["id"] and "Rua de homologação, 42" in detail_fast["service_address"] and detail_fast["site_id"]>0)
    check("OS sem título gera resumo automático",detail_fast["title"]==simple["description"])
    updated_description="Descrição editada sem título HML"
    req(f"/orders/{fast_order}",a,{**simple,"description":updated_description},method="PUT")
    updated=req(f"/orders/{fast_order}",a)
    check("Edição sem título atualiza resumo",updated["title"]==updated_description and updated["description"]==updated_description)
    long_description="Manutenção "+("equipamento " * 30).strip()
    long_order=req("/orders",operator,{**simple,"description":long_description,"title":""},expected=201)["id"]
    long_detail=req(f"/orders/{long_order}",a)
    check("Resumo limitado e descrição integral preservada",len(long_detail["title"])<=160 and long_detail["description"]==long_description)
    check("Edição sem local preserva endereço",req(f"/orders/{fast_order}",a)["service_address"]==detail_fast["service_address"])
    auto_equipment=req("/orders",operator,{**simple,"customer_id":customer,"equipment_id":equipment},expected=201)["id"]
    check("Ativo mantém vínculo interno ao local",req(f"/orders/{auto_equipment}",a)["site_id"]==site)
    req("/logout",tech,{})
    req("/me",tech,expected=401)
    # Revoke all other test sessions without exposing credentials.
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE company_id IN (%s,%s))",(cid,cid2))
        conn.execute("UPDATE contracts SET active=false WHERE company_id=%s",(cid,))
    print(f"SUCESSO: {len(results)} verificações; empresas fictícias {cid}, {cid2}; OS {oid}.",flush=True)
def audit_only():
    print("AUDITORIA SOMENTE LEITURA | contagens agregadas, sem dados pessoais",flush=True)
    checks=[
      ("OS recebidas sem pagamento registrado","SELECT count(*) n FROM work_orders w LEFT JOIN billing b ON b.order_id=w.id WHERE w.status='paid' AND b.paid_at IS NULL","Investigar histórico e cobrança; não alterar status sem conciliação."),
      ("Cobranças pagas com OS não recebida","SELECT count(*) n FROM billing b JOIN work_orders w ON w.id=b.order_id WHERE b.paid_at IS NOT NULL AND w.status<>'paid'","Conciliar pagamento e estado transacional."),
      ("OS a receber sem cobrança","SELECT count(*) n FROM work_orders w LEFT JOIN billing b ON b.order_id=w.id WHERE w.status='billed' AND b.order_id IS NULL","Conferir transição e integridade da cobrança."),
      ("Desconto de cobrança acima do bruto","SELECT count(*) n FROM billing WHERE discount>amount OR discount<0 OR amount<0","Revisar validações financeiras e registros legados."),
      ("OS com vínculo cliente/local inconsistente","SELECT count(*) n FROM work_orders w LEFT JOIN sites s ON s.id=w.site_id LEFT JOIN customers c ON c.id=w.customer_id WHERE s.id IS NULL OR c.id IS NULL OR s.customer_id<>w.customer_id OR s.company_id<>w.company_id OR c.company_id<>w.company_id","Investigar isolamento e integridade referencial."),
      ("OS com equipamento incompatível","SELECT count(*) n FROM work_orders w JOIN equipment e ON e.id=w.equipment_id WHERE e.company_id<>w.company_id OR e.site_id<>w.site_id","Validar vínculo equipamento/local."),
      ("OS atribuídas a técnico de outra empresa","SELECT count(*) n FROM work_orders w JOIN users u ON u.id=w.technician_id WHERE u.company_id<>w.company_id","Revisar isolamento de distribuição."),
      ("OS em execução sem técnico","SELECT count(*) n FROM work_orders WHERE status IN ('assigned','in_progress') AND technician_id IS NULL","Revisar atribuição e migrações."),
      ("OS aprovadas sem assinaturas registradas","SELECT count(*) n FROM work_orders WHERE status IN ('finance','billed','paid') AND (signature IS NULL OR signature='' OR technician_signature IS NULL OR technician_signature='')","Verificar registros legados e evidências de aceite."),
      ("OS em aprovação há mais de 48h","SELECT count(*) n FROM work_orders WHERE status='review' AND finished_at<now()-interval '48 hours'","Considerar alerta de SLA e fila prioritária."),
      ("OS em atendimento com agenda vencida","SELECT count(*) n FROM work_orders WHERE status IN ('assigned','in_progress') AND scheduled_at<now()","Considerar reagendamento, alerta e controle de atrasos."),
      ("Cobranças vencidas em aberto","SELECT count(*) n FROM billing b JOIN work_orders w ON w.id=b.order_id WHERE w.status='billed' AND b.paid_at IS NULL AND b.due_date<CURRENT_DATE","Considerar rotina de cobrança e acompanhamento."),
    ]
    for name,sql,advice in checks:
        try:
            with db() as c:
                c.execute("SET TRANSACTION READ ONLY")
                c.execute("SET LOCAL statement_timeout='10s'")
                n=c.execute(sql).fetchone()["n"]
            finding(name,n,advice)
        except Exception as exc:
            findings.append((name,None,"Revisar compatibilidade do esquema: "+type(exc).__name__))
            print("NÃO AVALIADO | "+name+" | "+type(exc).__name__,flush=True)
    print(f"AUDITORIA | {len(findings)} pontos de atenção (inclui indicadores operacionais, não necessariamente defeitos).",flush=True)

def summarize_timings():
    if not timings:return
    ordered=sorted(timings,key=lambda t:t[1],reverse=True)
    values=sorted(t[1] for t in timings)
    p95=values[max(0,(len(values)*95+99)//100-1)]
    print(f"DESEMPENHO | {len(values)} chamadas | p95={p95:.3f}s | máximo={values[-1]:.3f}s",flush=True)
    for endpoint,elapsed in ordered[:10]:print(f"LATÊNCIA | {elapsed:.3f}s | {endpoint}",flush=True)
    if p95>1:print("MELHORIA | p95 acima de 1s nesta execução; investigar índices, consultas e carga antes de concluir gargalo.",flush=True)
    print("COBERTURA | API/DB; não substitui teste interativo de mobile, assinatura por toque, acessibilidade ou envio real de mensagens.",flush=True)

if __name__=="__main__":
    if "--audit-only" in sys.argv:
        audit_only()
        sys.exit(0)
    try:main()
    except Exception as exc:
        print(f"FALHA após {len(results)} verificações | {phase} | {exc}",file=sys.stderr,flush=True)
        sys.exit(1)
    finally:
        summarize_timings()
        if created_tenants:
            try:
                with db() as c:
                    c.execute("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE company_id=ANY(%s))",(created_tenants,))
                    c.execute("DELETE FROM portal_tokens WHERE company_id=ANY(%s)",(created_tenants,))
                    c.execute("UPDATE integration_settings SET enabled=false WHERE company_id=ANY(%s)",(created_tenants,))
                    c.execute("UPDATE integration_clients SET token_hash=NULL,token_prefix=NULL,expires_at=NULL WHERE company_id=ANY(%s)",(created_tenants,))
                    c.execute("UPDATE contracts SET active=false WHERE company_id=ANY(%s)",(created_tenants,))
            except Exception as exc:print("ATENÇÃO: revogação de acessos de teste falhou:",type(exc).__name__,file=sys.stderr)
