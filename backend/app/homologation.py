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
    try:
        with urlopen(request,timeout=20) as r:status=r.status;raw=r.read()
    except HTTPError as e:status=e.code;raw=e.read()
    if status!=expected:raise AssertionError(f"{phase}: HTTP {status}, esperado {expected}; "+raw[:400].decode(errors="replace"))
    results.append(phase+" HTTP "+str(status));print("PASS | "+results[-1],flush=True)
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
    health=req("/health");check("Versão 1.1.0 e banco",health["version"]=="1.1.0" and health["database"]=="ok")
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
    req("/profiles/technician",a,{"name":"Técnico","base_role":"technician","modules":["orders","agenda","reports","customers","sites","equipment","catalog"]},method="PUT")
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
    site=req("/records/sites",a,{"customer_id":customer,"name":"Portaria","address":"Rua fictícia, 10"},expected=201)["id"]
    req("/records/sites",b,{"customer_id":customer,"name":"Inválido","address":"Teste"},expected=422)
    req("/records/catalog",a,{"category":"brand","name":"Fabricante HML"},expected=201)
    req("/records/catalog",a,{"category":"service","name":"Manutenção HML"},expected=201)
    req("/records/catalog",a,{"category":"equipment","name":"Câmera HML"},expected=201)
    check("Tipos de catálogo padrão",any(r["name"]=="Câmera CFTV" for r in req("/records/catalog",a)))
    equipment=req("/records/equipment",a,{"site_id":site,"name":"Câmera 01","kind":"Câmera HML","brand":"Fabricante HML","model":"TESTE","serial":"HML-01","location":"Portaria"},expected=201)["id"]
    check("QR PNG",req(f"/operations/equipment/{equipment}/qr",a,binary=True).startswith(b"\x89PNG"))
    req(f"/operations/equipment/{equipment}/qr",b,expected=404)
    req("/operations/templates",a,{"kind":"Câmera HML","item":"Verificar imagem"})
    req("/operations/inventory",a,{"name":"Conector HML","sku":"HML","kind":"material","price":"25.00","quantity":"10"})
    req("/operations/inventory",a,{"name":"Hora técnica HML","kind":"labor","price":"100.00","quantity":"0"})
    cat=req("/operations/catalogs",a);pid=next(r["id"] for r in cat["inventory"] if r["kind"]=="material");template=cat["templates"][0]["id"]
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
    check("Agenda operador",any(x["id"]==oid for x in req("/dashboard/overview",operator)["calendar"]))
    req(path+"/assign",supervisor,{"technician_id":roles["technician3"][0]},expected=422)
    req(path,b,expected=404);req(path,other,expected=404)
    req(path+"/assign",supervisor,{"technician_id":tid})
    req(path+"/start",tech,{})
    req(path+"/visit",tech,{"reason":"Visita improdutiva simulada"})
    req(path+"/assign",supervisor,{"technician_id":tid,"scheduled_at":order["scheduled_at"]})
    req(path+"/start",tech,{})
    req(path+"/checklist",tech,{"template_id":template,"answer":"ok","note":"Imagem normal"})
    req(path+"/evidence",tech,{"kind":"before","caption":"Imagem sintética antes","content":image_data()})
    req(path+"/evidence",tech,{"kind":"after","caption":"Imagem sintética depois","content":image_data()})
    req(path+"/materials",tech,{"product_id":pid,"quantity":"99"},expected=422)
    req(path+"/materials",tech,{"product_id":pid,"quantity":"2"})
    ops=req(path+"/operations",tech);check("Checklist e duas fotos",ops["templates"][0]["answer"]=="ok" and len(ops["evidence"])==2)
    check("Valores ocultos do técnico",ops["quote"] is None and all("unit_price" not in x for x in ops["materials"]))
    req(path,supervisor,order,method="PUT",expected=409)
    eid=ops["evidence"][0]["id"]
    check("Evidência JPEG",req(path+f"/evidence/{eid}",tech,binary=True).startswith(b"\xff\xd8"))
    req(path+f"/evidence/{eid}",b,expected=404)
    check("Estoque baixado",Decimal(next(r["quantity"] for r in req("/operations/catalogs",a)["inventory"] if r["id"]==pid))==8)
    req(path+"/quote",supervisor,{"labor":"100.00","discount":"10.00"})
    req(path+"/quote/decision",supervisor,{"approve":True,"customer_name":"Cliente fictício"})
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
    req(path+"/bill",finance,bill)
    req(path+"/pay",finance,{"method":"pix"})
    check("OS recebida",req(path,finance)["status"]=="paid")
    req(path+"/pay",finance,{"method":"pix"},expected=409)
    check("Histórico do equipamento",any(r["id"]==oid for r in req(f"/operations/equipment/{equipment}/history",a)))
    check("Dashboard",req("/operations/dashboard",a)["counts"]["paid"]==1)
    check("Relatório financeiro",Decimal(req("/reports",finance)["received"])==140)
    check("CSV exportado",b"Manuten" in req("/reports/csv",a,binary=True))
    check("Auditoria",any(r["order_id"]==oid and r["action"]=="paid" for r in req("/audit",a)))
    req("/audit",tech,expected=403)
    # No SMTP/WhatsApp network requests. Save fictional settings then clear SMTP.
    req("/communications",a,{"smtp_host":"smtp.hostinger.com","smtp_port":587,"smtp_security":"starttls","smtp_user":"hml@example.invalid","smtp_from":"hml@example.invalid","smtp_password":"credencial-ficticia","whatsapp_number":"5561000000000","whatsapp_mode":"manual"},method="PUT")
    cfg=req("/communications",a);check("Credencial não exposta",cfg["smtp_password_set"] and "smtp_secret" not in cfg and "smtp_password" not in cfg)
    req("/communications",tech,expected=403)
    req("/communications",a,{"whatsapp_number":"5561000000000","whatsapp_mode":"manual","smtp_password":""},method="PUT")
    check("Link WhatsApp sem envio",req(path+"/message",a,{"channel":"whatsapp","message":"TESTE NÃO ENVIAR"})["url"].startswith("https://wa.me/"))
    check("Teste WhatsApp manual",req("/communications/test",a,{"channel":"whatsapp","recipient":"5561000000000"})["url"].startswith("https://wa.me/"))
    req("/communications/test",a,{"channel":"email","recipient":"hml@example.invalid"},expected=503)
    portal_email=f"solicitante-{RUN}@example.invalid"
    req("/operations/portal/accounts",a,{"customer_id":customer,"name":"Solicitante HML","email":portal_email,"password":PASSWORD},expected=201)
    portal_login=req("/portal/login",body={"email":portal_email,"password":PASSWORD})["token"]
    request={"site_id":site,"equipment_id":equipment,"title":"Solicitação HML","description":"Abertura pelo portal","requester_name":"Solicitante HML"}
    req("/portal/requests",portal_login,{**request,"site_id":999999999},expected=422)
    new_id=req("/portal/requests",portal_login,request,expected=201)["id"]
    check("Solicitação aparece na fila",req(f"/orders/{new_id}",a)["request_source"]=="portal")
    check("Tipos do catálogo no portal", "Câmera HML" in req("/portal",portal_login)["equipment_types"])
    new_site_req={**request,"site_id":None,"equipment_id":None,"equipment_type":"Câmera HML","new_site_name":"Nova unidade HML","new_site_address":"Endereço fictício"}
    req("/portal/requests",portal_login,{**new_site_req,"equipment_type":"Tipo inexistente"},expected=422)
    new_site_id=req("/portal/requests",portal_login,new_site_req,expected=201)["id"]
    check("Pedido sem ativo cadastrado",req(f"/orders/{new_site_id}",a)["requested_equipment_type"]=="Câmera HML")
    req("/portal/logout",portal_login,{})
    req("/portal",portal_login,expected=401)
    portal=req("/operations/portal",a,{"customer_id":customer,"days":1})["token"]
    check("Portal filtra cliente",any(r["id"]==oid for r in req("/portal",portal)["orders"]))
    check("PDF portal",req(f"/portal/orders/{oid}/pdf",portal,binary=True).startswith(b"%PDF"))
    req("/operations/portal/"+str(customer),a,method="DELETE")
    req("/portal",portal,expected=401)
    today=date.today();req("/operations/contracts",a,{"customer_id":customer,"site_id":site,"equipment_id":equipment,"name":"Contrato HML","starts":str(today),"ends":str(today+timedelta(days=365)),"monthly":"850","interval_days":30,"next_date":str(today)})
    check("Contrato cadastrado",len(req("/operations/contracts",a))==1)
    # Scheduler must generate exactly one due OS; don't call generator on live tenants.
    deadline=time.monotonic()+95
    while time.monotonic()<deadline:
        with db() as conn:
            runs=conn.execute("SELECT count(*) AS n FROM contract_runs r JOIN contracts k ON k.id=r.contract_id WHERE k.company_id=%s",(cid,)).fetchone()["n"]
        if runs:break
        time.sleep(5)
    check("Scheduler gera preventiva única",runs==1)
    adm_dash=req("/dashboard/overview",a)
    tech_dash=req("/dashboard/overview",tech)
    sup_dash=req("/dashboard/overview",supervisor)
    fin_dash=req("/dashboard/overview",finance)
    check("Painel admin financeiro e cadastros",adm_dash["role"]=="admin" and adm_dash["financial"] and adm_dash["records"]["customers"]>=1)
    check("Painel técnico sem dados financeiros ou cadastros globais",tech_dash["role"]=="technician" and not tech_dash["financial"] and "finance" not in tech_dash and tech_dash["records"]=={} and not tech_dash["technicians"])
    check("Painel supervisor sem valores financeiros",sup_dash["role"]=="supervisor" and not sup_dash["financial"] and "finance" not in sup_dash)
    check("Painel financeiro com valores",fin_dash["role"]=="finance" and fin_dash["financial"] and "received_month" in fin_dash["finance"])
    check("Painel isolado por empresa",req("/dashboard/overview",b)["counts"]=={})

    check("API começa desativada",not req("/integrations",a)["enabled"])
    req("/integrations",tech,expected=403)
    cl=req("/integrations/clients",a,{"name":"HML API","scopes":["customers:read","orders:read","orders:write"]},expected=201)
    ip=f"/integrations/clients/{cl['id']}"
    req(ip+"/token",b,{"days":1},expected=404)
    it=req(ip+"/token",a,{"days":1})["token"]
    req("/integration/v1/customers",it,expected=401)
    req("/integrations",a,{"enabled":True},method="PUT")
    check("Consulta externa isolada",any(r["id"]==customer for r in req("/integration/v1/customers",it)["items"]))
    req("/integration/v1/equipment",it,expected=403)
    req("/me",it,expected=401)
    req("/integration/v1/orders",a,expected=401)
    order={"customer_id":customer,"site_id":site,"equipment_id":equipment,"title":"OS integração HML","description":"Teste de integração","kind":"corretiva","priority":"normal"}
    req("/integration/v1/orders",it,{**order,"site_id":999999999},expected=422)
    ext=req("/integration/v1/orders",it,order,expected=201)["id"]
    check("OS criada pela API",req(f"/orders/{ext}",a)["request_source"]=="integration")
    check("Histórico de integração",any(e["order_id"]==ext for e in req("/integrations",a)["events"]))
    cfg=req("/integrations",a)
    check("Token não exposto na listagem",all("token_hash" not in x and "token" not in x for x in cfg["clients"]))
    it2=req(ip+"/token",a,{"days":1})["token"]
    req("/integration/v1/orders",it,expected=401)
    req("/integration/v1/orders",it2)
    req("/integrations",a,{"enabled":False},method="PUT")
    req("/integration/v1/orders",it2,expected=401)
    req("/integrations",a,{"enabled":True},method="PUT")
    req(ip+"/revoke",a,{})
    req("/integration/v1/orders",it2,expected=401)
    req("/integrations",a,{"enabled":False},method="PUT")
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
    equipment_import=batch_file("equipment",[[site,"Equipamento Excel "+RUN,"Câmera HML","","","EXCEL-"+RUN]])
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
    contract_import=batch_file("contracts",[["Contrato Excel "+RUN,customer,site,equipment,str(date.today()),str(date.today()+timedelta(days=365)),"100,50",30,str(date.today()+timedelta(days=30))]])
    check("Contrato de outra empresa rejeitado",req("/records/contracts/import",b,{"content":contract_import,"confirm":True})["imported"]==0)
    check("Importação Excel de contrato",req("/records/contracts/import",a,{"content":contract_import,"confirm":True})["imported"]==1)
    check("Contrato duplicado rejeitado",req("/records/contracts/import",a,{"content":contract_import,"confirm":True})["imported"]==0)
    req("/logout",tech,{})
    req("/me",tech,expected=401)
    # Revoke all other test sessions without exposing credentials.
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE company_id IN (%s,%s))",(cid,cid2))
        conn.execute("UPDATE contracts SET active=false WHERE company_id=%s",(cid,))
    print(f"SUCESSO: {len(results)} verificações; empresas fictícias {cid}, {cid2}; OS {oid}.",flush=True)
if __name__=="__main__":
    try:main()
    except Exception as exc:
        print(f"FALHA após {len(results)} verificações | {phase} | {exc}",file=sys.stderr,flush=True)
        sys.exit(1)
    finally:
        if created_tenants:
            try:
                with db() as c:
                    c.execute("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE company_id=ANY(%s))",(created_tenants,))
                    c.execute("DELETE FROM portal_tokens WHERE company_id=ANY(%s)",(created_tenants,))
                    c.execute("UPDATE integration_settings SET enabled=false WHERE company_id=ANY(%s)",(created_tenants,))
                    c.execute("UPDATE integration_clients SET token_hash=NULL,token_prefix=NULL,expires_at=NULL WHERE company_id=ANY(%s)",(created_tenants,))
                    c.execute("UPDATE contracts SET active=false WHERE company_id=ANY(%s)",(created_tenants,))
            except Exception as exc:print("ATENÇÃO: revogação de acessos de teste falhou:",type(exc).__name__,file=sys.stderr)
