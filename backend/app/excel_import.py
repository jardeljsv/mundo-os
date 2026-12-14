"""Validated XLSX import for customer and equipment records."""
import base64, binascii, io, re, zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from psycopg.errors import UniqueViolation
from xml.etree.ElementTree import ParseError
from openpyxl.utils.exceptions import InvalidFileException
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from app.main import db, operational, access, models, defaults, NewUser, available_profiles, password_hash
from app.operations import Contract
from app.workflow import resolve_customer_site

router=APIRouter(prefix="/api/records")
MAX_BYTES=2*1024*1024
MAX_ROWS=1000
FIELDS={
 "customers":[("name","Nome / razão social"),("kind","Tipo de pessoa (PF/PJ)"),("document","CPF / CNPJ"),("trade_name","Nome fantasia"),("email","E-mail"),("phone","Telefone / WhatsApp"),("contact_name","Responsável"),("alternate_phone","Telefone alternativo"),("billing_email","E-mail financeiro"),("state_registration","Inscrição estadual"),("municipal_registration","Inscrição municipal"),("postal_code","CEP"),("street","Logradouro"),("street_number","Número"),("complement","Complemento"),("district","Bairro"),("city","Cidade"),("state","UF"),("notes","Observações")],
 "equipment":[("customer_id","ID do cliente"),("name","Identificação do equipamento"),("kind","Tipo de equipamento"),("brand","Fabricante"),("model","Modelo"),("serial","Número de série"),("location","Posição do equipamento")],
 "contracts":[("name","Nome do contrato"),("customer_id","ID do cliente"),("equipment_id","ID do equipamento (opcional)"),("starts","Início"),("ends","Fim"),("monthly","Mensalidade"),("interval_days","Periodicidade (dias)"),("next_date","Próxima preventiva")],
 "users":[("name","Nome"),("email","E-mail"),("password","Senha inicial"),("role","ID do perfil padrão"),("roles","IDs dos perfis adicionais (separados por ;)")]
}
REQUIRED={"customers":{"name","kind"},"equipment":{"customer_id","name","kind"},"contracts":{"name","customer_id","starts","ends","monthly","interval_days","next_date"},"users":{"name","email","password","role"}}
IMPORT_MODELS={**models,"contracts":Contract,"users":NewUser}
def max_rows(resource):return 100 if resource=="users" else MAX_ROWS
class Batch(BaseModel):
    content:str=Field(repr=False)
    confirm:bool=False
def permission(resource,u):
    if resource=="contracts" or resource not in FIELDS:raise HTTPException(404,"Importação indisponível")
    if resource=="users" and u["role"]!="admin":raise HTTPException(403,"Somente administradores podem importar usuários")
    if not access(u,resource):raise HTTPException(403,"Módulo não autorizado")
def sheet(ws,headers,rows):
    ws.append(headers)
    for cell in ws[1]:
        cell.fill=PatternFill("solid",fgColor="153B50");cell.font=Font(bold=True,color="FFFFFF");cell.alignment=Alignment(wrap_text=True,vertical="center")
    ws.row_dimensions[1].height=30
    for values in rows:
        ws.append(values)
        for cell in ws[ws.max_row]:
            if isinstance(cell.value,str):cell.data_type="s";cell.number_format="@"
    ws.freeze_panes="A2"
    for i,header in enumerate(headers,1):ws.column_dimensions[get_column_letter(i)].width=min(42,max(20,len(header)+4))
    ws.auto_filter.ref=ws.dimensions

@router.get("/{resource}/import/template")
def template(resource:str,u=Depends(operational)):
    permission(resource,u)
    wb=Workbook();ws=wb.active;ws.title="Importação"
    sheet(ws,[label for _,label in FIELDS[resource]],[])
    for i,(k,_) in enumerate(FIELDS[resource],1):
        if k not in ("site_id","customer_id","equipment_id","interval_days","monthly"):ws.column_dimensions[get_column_letter(i)].number_format="@"
    guide=wb.create_sheet("Instruções")
    lines=["Preencha apenas a aba Importação; preserve os títulos das colunas.",f"Uma linha por registro. Limite: {max_rows(resource)} linhas e arquivo de 2 MB.","Não use fórmulas, células mescladas ou macros.","Documento, telefone, CEP e número de série devem ser texto para preservar zeros.","Campos obrigatórios: "+", ".join(label for k,label in FIELDS[resource] if k in REQUIRED[resource]),"A validação não grava registros; confirme a importação somente após revisar.","Duplicados são rejeitados; registros existentes não são atualizados."]
    if resource=="customers":lines.append("Tipo de pessoa: PF (física) ou PJ (jurídica). UF: duas letras.")
    elif resource=="equipment":
        lines.append("Use o ID do cliente e o tipo exatamente como nas abas de referência. O endereço vem do cadastro do cliente.")
        with db() as c:
            customers=c.execute("SELECT id,name,document FROM customers WHERE company_id=%s ORDER BY name",(u["company_id"],)).fetchall()
            types=c.execute("SELECT name FROM catalog WHERE company_id=%s AND category='equipment' ORDER BY name",(u["company_id"],)).fetchall()
        sheet(wb.create_sheet("Clientes"),["ID","Nome","CPF/CNPJ"],[(r["id"],r["name"],r["document"]) for r in customers])
        sheet(wb.create_sheet("Tipos de equipamento"),["Tipo"],[(x,) for x in sorted(set(defaults)|{r["name"] for r in types})])
    elif resource=="contracts":
        lines.append("Use os IDs das abas de referência. Datas DD/MM/AAAA ou AAAA-MM-DD; a próxima preventiva deve estar dentro da vigência.")
        lines.append("Mensalidade: número sem R$ (ex. 1500,50). Periodicidade: de 1 a 366 dias. Datas já vencidas podem gerar OS preventiva automaticamente.")
        with db() as c:
            customers=c.execute("SELECT id,name FROM customers WHERE company_id=%s ORDER BY name",(u["company_id"],)).fetchall()
            equipment=c.execute("SELECT e.id,s.customer_id,e.name FROM equipment e JOIN sites s ON s.id=e.site_id AND s.company_id=e.company_id WHERE e.company_id=%s ORDER BY e.name",(u["company_id"],)).fetchall()
        sheet(wb.create_sheet("Clientes"),["ID","Nome"],[(r["id"],r["name"]) for r in customers])
        sheet(wb.create_sheet("Equipamentos"),["ID","ID cliente","Nome"],[(r["id"],r["customer_id"],r["name"]) for r in equipment])
    elif resource=="users":
        lines.extend(["Use o ID exato do perfil padrão; perfis adicionais opcionais separados por ponto e vírgula.","No assistente inteligente, deixe a coluna de senha vazia: as credenciais serão geradas na confirmação. Apenas a API de importação legada exige senha inicial.","Contas existentes não são alteradas. Revise cuidadosamente perfis administrativos."])
        with db() as c:profiles=available_profiles(c,u["company_id"])
        sheet(wb.create_sheet("Perfis de acesso"),["ID do perfil","Nome"],[(k,v["name"]) for k,v in profiles.items()])
    sheet(guide,["Como preencher"],[(x,) for x in lines]);guide.column_dimensions["A"].width=110
    output=io.BytesIO();wb.save(output)
    return StreamingResponse(iter([output.getvalue()]),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Content-Disposition":f"attachment; filename=modelo-{resource}.xlsx","Cache-Control":"no-store"})

def parse(resource,content):
    try:
        if not content or len(content)>2800000:raise ValueError("Arquivo superior ao limite")
        raw=base64.b64decode(content,validate=True)
        if len(raw)>MAX_BYTES:raise ValueError("Arquivo superior a 2 MB")
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if len(z.infolist())>100 or sum(x.file_size for x in z.infolist())>20*1024*1024:raise ValueError("Planilha muito grande")
            if any("vbaProject" in x.filename for x in z.infolist()):raise ValueError("Macros não permitidas")
        wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=False,keep_links=False)
    except (ValueError,binascii.Error,zipfile.BadZipFile,KeyError,OSError,InvalidFileException,ParseError,TypeError):raise HTTPException(422,"Arquivo Excel inválido ou superior ao limite")
    try:
        if "Importação" not in wb.sheetnames:raise HTTPException(422,"Use a aba Importação do modelo")
        ws=wb["Importação"];fields=FIELDS[resource]
        if (ws.max_row or 0)>max_rows(resource)+1 or (ws.max_column or 0)>len(fields):raise HTTPException(422,f"Limite de {max_rows(resource)} linhas; preserve as colunas do modelo")
        iterator=ws.iter_rows(max_col=len(fields),max_row=max_rows(resource)+1)
        first=next(iterator)
        if [str(cell.value or "").strip() for cell in first]!=[label for _,label in fields]:raise HTTPException(422,"Cabeçalho diferente do modelo. Baixe uma nova planilha.")
        rows=[]
        for number,cells in enumerate(iterator,2):
            if all(cell.value is None or str(cell.value).strip()=="" for cell in cells):continue
            try:
                data={}
                for (key,label),cell in zip(fields,cells):
                    value=cell.value
                    if getattr(cell,"data_type",None)=="f":raise ValueError(f"{label}: fórmulas não permitidas")
                    if value is None or str(value).strip()=="":continue
                    if key in ("site_id","customer_id","equipment_id","interval_days"):
                        value=str(value).strip()
                        if not re.fullmatch(r"[0-9]+",value):raise ValueError(f"{label}: informe um número inteiro positivo")
                        data[key]=int(value)
                        if data[key]<=0:raise ValueError(f"{label}: informe um número positivo")
                    elif key in ("starts","ends","next_date"):
                        if isinstance(value,datetime):value=value.date()
                        elif not isinstance(value,date):
                            try:value=date.fromisoformat(str(value).strip())
                            except ValueError:value=datetime.strptime(str(value).strip(),"%d/%m/%Y").date()
                        data[key]=value
                    elif key=="monthly":
                        value=str(value).strip()
                        if "," in value:value=value.replace(".","").replace(",",".")
                        try:data[key]=Decimal(value)
                        except InvalidOperation:raise ValueError("Mensalidade inválida")
                        if not data[key].is_finite():raise ValueError("Mensalidade inválida")
                    elif key=="roles":
                        data[key]=list(dict.fromkeys(v.strip() for v in str(value).split(";") if v.strip()))
                    elif key=="password":
                        if not isinstance(value,str):raise ValueError("Senha inicial deve ser texto")
                        data[key]=value
                    else:
                        if not isinstance(value,(str,int,float)) or isinstance(value,bool):raise ValueError(f"{label}: use texto")
                        if key in ("document","phone","alternate_phone","postal_code","serial") and not isinstance(value,str):
                            raise ValueError(f"{label}: formate a célula como texto para preservar zeros")
                        data[key]=str(value).strip()
                        if key in ("kind","state") and resource=="customers":data[key]=data[key].upper()
                for key,label in fields:
                    if key in REQUIRED[resource] and (key not in data or data[key]==""):raise ValueError(f"{label}: obrigatório")
                if resource=="users":
                    data["email"]=data["email"].strip().lower()
                    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",data["email"]):raise ValueError("E-mail inválido")
                    data["roles"]=list(dict.fromkeys([data["role"],*data.get("roles",[])]))
                rows.append((number,IMPORT_MODELS[resource].model_validate(data).model_dump(),None))
            except ValidationError as exc:
                rows.append((number,None,"; ".join(f"{dict(fields).get(str(e['loc'][0]),str(e['loc'][0]))}: valor inválido" for e in exc.errors())))
            except ValueError as exc:rows.append((number,None,str(exc)))
        if not rows:raise HTTPException(422,"Nenhum registro preenchido")
        return rows
    except (ParseError,ValueError,KeyError,TypeError,StopIteration,zipfile.BadZipFile):raise HTTPException(422,"Planilha inválida")
    finally:wb.close()

def norm(v):return str(v or "").strip().casefold()
def doc_key(v):return re.sub(r"[^0-9a-z]","",norm(v))
def keys(resource,r):
    if resource=="customers":
        doc=doc_key(r.get("document"))
        return [("documento",doc)] if doc else [("nome",norm(r["name"]),r["kind"])]
    if resource=="users":return [("e-mail",norm(r["email"]))]
    if resource=="contracts":return [("contrato",r["customer_id"],norm(r["name"]))]
    result=[("identificação",r["customer_id"],norm(r["name"]))]
    if norm(r.get("serial")):result.append(("número de série",norm(r["serial"])))
    return result

@router.post("/{resource}/import")
def import_records(resource:str,batch:Batch,u=Depends(operational)):
    permission(resource,u)
    rows=parse(resource,batch.content)
    return process_rows(resource,rows,batch.confirm,u)

def process_rows(resource,rows,confirm,u,skip_duplicates=False,history=False,update_lines=()):
    cid=u["company_id"];skipped=0;updates=[];processed=[]
    errors=[];valid=[]
    with db() as c:
        if confirm:c.execute("SELECT pg_advisory_xact_lock(%s)",(cid,))
        if resource=="users":
            emails=[r["email"] for _,r,e in rows if r and not e]
            existing=c.execute("SELECT email FROM users WHERE lower(email)=ANY(%s::text[])",(emails,)).fetchall()
            profiles=available_profiles(c,cid)
        elif resource=="equipment":existing=c.execute("SELECT e.*,s.customer_id FROM equipment e JOIN sites s ON s.id=e.site_id AND s.company_id=e.company_id WHERE e.company_id=%s",(cid,)).fetchall()
        else:existing=c.execute(f"SELECT * FROM {resource} WHERE company_id=%s",(cid,)).fetchall()
        matches={}
        for r in existing:
            for k in keys(resource,r):matches.setdefault(k,[]).append(r)
        known=set(matches);seen=set();updated_ids=set()
        if resource in ("equipment","contracts"):
            customers={r["id"] for r in c.execute("SELECT id FROM customers WHERE company_id=%s",(cid,)).fetchall()}
        if resource=="equipment":
            types=set(defaults)|{r["name"] for r in c.execute("SELECT name FROM catalog WHERE company_id=%s AND category='equipment'",(cid,)).fetchall()}
        if resource=="contracts":
            equipment_by_id={r["id"]:r["customer_id"] for r in c.execute("SELECT e.id,s.customer_id FROM equipment e JOIN sites s ON s.id=e.site_id AND s.company_id=e.company_id WHERE e.company_id=%s",(cid,)).fetchall()}
        for line,row,error in rows:
            if not error and resource=="equipment":
                if row["customer_id"] not in customers:error="Cliente inexistente nesta empresa"
                elif row["kind"] not in types:error="Tipo de equipamento não cadastrado"
            if not error and resource=="contracts":
                if row["customer_id"] not in customers:error="Cliente inexistente nesta empresa"
                elif row["equipment_id"] is not None and equipment_by_id.get(row["equipment_id"])!=row["customer_id"]:error="Equipamento não pertence ao cliente"
                elif not row["starts"]<=row["next_date"]<=row["ends"]:error="Próxima preventiva fora da vigência"
            if not error and resource=="users":
                if any(k not in profiles for k in row["roles"]):error="Perfil de acesso inexistente nesta empresa"
            if not error:
                duplicate=next((k for k in keys(resource,row) if k in known),None)
                if duplicate:
                    row_keys=keys(resource,row)
                    candidates={r["id"] for k in row_keys for r in matches.get(k,[]) if "id" in r}
                    if line in update_lines and resource=="customers" and len(candidates)==1 and not any(k in seen for k in row_keys) and not candidates.intersection(updated_ids):
                        target=next(iter(candidates));updates.append((target,row));updated_ids.add(target);seen.update(row_keys);continue
                    if skip_duplicates and line not in update_lines:
                        skipped+=1;continue
                    error="Registro duplicado: "+duplicate[0]
            if not error and line in update_lines:error="Atualização requer duplicidade única de cliente existente"
            if error:errors.append({"line":line,"message":error})
            else:
                known.update(keys(resource,row));seen.update(keys(resource,row));valid.append(row);processed.append((line,row))
        if confirm and not errors:
            if resource=="equipment":
                from app.main import seed
                seed(c,cid)
            for target,row in updates:
                # Only explicitly selected client rows; tenant scoped, no account or contract changes.
                values={k:v for k,v in row.items() if v not in ("",None)}
                c.execute("UPDATE customers SET "+",".join(k+"=%s" for k in values)+" WHERE company_id=%s AND id=%s",(*values.values(),cid,target))
            for row in valid:
                if resource=="users":
                    try:
                        c.execute("INSERT INTO users(company_id,name,email,password_hash,role,roles,default_profile) VALUES(%s,%s,%s,%s,%s,%s,%s)",(cid,row["name"],row["email"],password_hash(row["password"]),profiles[row["role"]]["base_role"],row["roles"],row["role"]))
                    except UniqueViolation:raise HTTPException(409,"E-mail já cadastrado; valide a planilha novamente.")
                    continue
                if resource in ("equipment","contracts"):
                    row=dict(row)
                    row["site_id"],_=resolve_customer_site(c,cid,row["customer_id"],row.get("equipment_id"))
                    if resource=="equipment":row.pop("customer_id")
                cols=",".join(row);placeholders=",".join(["%s"]*(len(row)+1))
                c.execute(f"INSERT INTO {resource}(company_id,{cols}) VALUES({placeholders})",(cid,*row.values()))
        if history and confirm and not errors:
            c.execute("INSERT INTO import_history(company_id,user_id,resource,total,imported,updated,skipped) VALUES(%s,%s,%s,%s,%s,%s,%s)",(cid,u["id"],resource,len(rows),len(valid),len(updates),skipped))
    return {"total":len(rows),"valid":len(valid)+len(updates),"errors":errors,"imported":len(valid) if confirm and not errors else 0,"will_update":len(updates),"updated":len(updates) if confirm and not errors else 0,"skipped":skipped,"credentials":[{"email":r["email"],"password":r["password"]} for _,r in processed] if history and confirm and not errors and resource=="users" else []}
