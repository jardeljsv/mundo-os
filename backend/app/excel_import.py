"""Validated XLSX import for customer and equipment records."""
import base64, binascii, io, re, zipfile
from xml.etree.ElementTree import ParseError
from openpyxl.utils.exceptions import InvalidFileException
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from app.main import db, operational, access, models, defaults

router=APIRouter(prefix="/api/records")
MAX_BYTES=2*1024*1024
MAX_ROWS=1000
FIELDS={
 "customers":[("name","Nome / razão social"),("kind","Tipo de pessoa (PF/PJ)"),("document","CPF / CNPJ"),("trade_name","Nome fantasia"),("email","E-mail"),("phone","Telefone / WhatsApp"),("contact_name","Responsável"),("alternate_phone","Telefone alternativo"),("billing_email","E-mail financeiro"),("state_registration","Inscrição estadual"),("municipal_registration","Inscrição municipal"),("postal_code","CEP"),("street","Logradouro"),("street_number","Número"),("complement","Complemento"),("district","Bairro"),("city","Cidade"),("state","UF"),("notes","Observações")],
 "equipment":[("site_id","ID do local"),("name","Identificação do equipamento"),("kind","Tipo de equipamento"),("brand","Fabricante"),("model","Modelo"),("serial","Número de série"),("location","Local de instalação")]
}
REQUIRED={"customers":{"name","kind"},"equipment":{"site_id","name","kind"}}
class Batch(BaseModel):
    content:str=Field(min_length=1,max_length=2800000)
    confirm:bool=False
def permission(resource,u):
    if resource not in FIELDS:raise HTTPException(404,"Importação indisponível")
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
        if k!="site_id":ws.column_dimensions[get_column_letter(i)].number_format="@"
    guide=wb.create_sheet("Instruções")
    lines=["Preencha apenas a aba Importação; preserve os títulos das colunas.","Uma linha por registro. Limite: 1.000 linhas e arquivo de 2 MB.","Não use fórmulas, células mescladas ou macros.","Documento, telefone, CEP e número de série devem ser texto para preservar zeros.","Campos obrigatórios: "+", ".join(label for k,label in FIELDS[resource] if k in REQUIRED[resource]),"A validação não grava registros; confirme a importação somente após revisar.","Duplicados são rejeitados; registros existentes não são atualizados."]
    if resource=="customers":lines.append("Tipo de pessoa: PF (física) ou PJ (jurídica). UF: duas letras.")
    else:
        lines.append("Use o ID do local e o tipo exatamente como nas abas de referência. Cadastre os locais antes de importar.")
        with db() as c:
            sites=c.execute("SELECT s.id,cu.name AS customer,s.name,s.address FROM sites s JOIN customers cu ON cu.id=s.customer_id AND cu.company_id=s.company_id WHERE s.company_id=%s ORDER BY cu.name,s.name",(u["company_id"],)).fetchall()
            types=c.execute("SELECT name FROM catalog WHERE company_id=%s AND category='equipment' ORDER BY name",(u["company_id"],)).fetchall()
        sheet(wb.create_sheet("Locais cadastrados"),["ID do local","Cliente","Local","Endereço"],[(r["id"],r["customer"],r["name"],r["address"]) for r in sites])
        sheet(wb.create_sheet("Tipos de equipamento"),["Tipo"],[(x,) for x in sorted(set(defaults)|{r["name"] for r in types})])
    sheet(guide,["Como preencher"],[(x,) for x in lines]);guide.column_dimensions["A"].width=110
    output=io.BytesIO();wb.save(output)
    return StreamingResponse(iter([output.getvalue()]),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Content-Disposition":f"attachment; filename=modelo-{resource}.xlsx","Cache-Control":"no-store"})

def parse(resource,content):
    try:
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
        if (ws.max_row or 0)>MAX_ROWS+1 or (ws.max_column or 0)>len(fields):raise HTTPException(422,"Limite de 1.000 linhas; preserve as colunas do modelo")
        iterator=ws.iter_rows(max_col=len(fields),max_row=MAX_ROWS+1)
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
                    if key=="site_id":
                        value=str(value).strip()
                        if not re.fullmatch(r"[0-9]+",value):raise ValueError("ID do local deve ser um número inteiro")
                        data[key]=int(value)
                    else:
                        if not isinstance(value,(str,int,float)) or isinstance(value,bool):raise ValueError(f"{label}: use texto")
                        if key in ("document","phone","alternate_phone","postal_code","serial") and not isinstance(value,str):
                            raise ValueError(f"{label}: formate a célula como texto para preservar zeros")
                        data[key]=str(value).strip()
                        if key in ("kind","state") and resource=="customers":data[key]=data[key].upper()
                for key,label in fields:
                    if key in REQUIRED[resource] and not data.get(key):raise ValueError(f"{label}: obrigatório")
                rows.append((number,models[resource].model_validate(data).model_dump(),None))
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
    result=[("identificação",r["site_id"],norm(r["name"]))]
    if norm(r.get("serial")):result.append(("número de série",norm(r["serial"])))
    return result

@router.post("/{resource}/import")
def import_records(resource:str,batch:Batch,u=Depends(operational)):
    permission(resource,u)
    rows=parse(resource,batch.content);cid=u["company_id"]
    errors=[];valid=[]
    with db() as c:
        if batch.confirm:c.execute("SELECT pg_advisory_xact_lock(%s)",(cid,))
        existing=c.execute(f"SELECT * FROM {resource} WHERE company_id=%s",(cid,)).fetchall()
        known={k for r in existing for k in keys(resource,r)}
        if resource=="equipment":
            sites={r["id"] for r in c.execute("SELECT id FROM sites WHERE company_id=%s",(cid,)).fetchall()}
            types=set(defaults)|{r["name"] for r in c.execute("SELECT name FROM catalog WHERE company_id=%s AND category='equipment'",(cid,)).fetchall()}
        for line,row,error in rows:
            if not error and resource=="equipment":
                if row["site_id"] not in sites:error="Local inexistente nesta empresa"
                elif row["kind"] not in types:error="Tipo de equipamento não cadastrado"
            if not error:
                duplicate=next((k for k in keys(resource,row) if k in known),None)
                if duplicate:error="Registro duplicado: "+duplicate[0]
            if error:errors.append({"line":line,"message":error})
            else:
                known.update(keys(resource,row));valid.append(row)
        if batch.confirm and not errors:
            if resource=="equipment":
                from app.main import seed
                seed(c,cid)
            for row in valid:
                cols=",".join(row);placeholders=",".join(["%s"]*(len(row)+1))
                c.execute(f"INSERT INTO {resource}(company_id,{cols}) VALUES({placeholders})",(cid,*row.values()))
    return {"total":len(rows),"valid":len(valid),"errors":errors,"imported":len(valid) if batch.confirm and not errors else 0}
