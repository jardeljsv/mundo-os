"""Guided spreadsheet import: mapping, reference resolution and audited batch processing."""
import base64,csv,io,re,secrets,unicodedata,zipfile
from datetime import date,datetime
from fastapi import APIRouter,Depends,HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel,Field
from openpyxl import Workbook,load_workbook
from app.main import db,operational,access,available_profiles,defaults
from app.excel_import import FIELDS,REQUIRED,MAX_BYTES,max_rows,permission,parse,process_rows
router=APIRouter(prefix="/api/records")
def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS import_history(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,company_id bigint NOT NULL REFERENCES companies(id),user_id bigint NOT NULL REFERENCES users(id),resource text NOT NULL,total integer NOT NULL,imported integer NOT NULL,updated integer NOT NULL,skipped integer NOT NULL,created_at timestamptz NOT NULL DEFAULT now())""")
def norm(v):return re.sub(r"[^a-z0-9]+","",unicodedata.normalize("NFKD",str(v or "")).encode("ascii","ignore").decode().lower())
def headers_for(resource):
    result=[(k,v) for k,v in FIELDS[resource] if k!="password"]
    if resource=="equipment":result.insert(0,("customer_ref","Cliente (nome ou CPF/CNPJ)"))
    return result
ALIASES={"name":["nome","empresa","razao social","identificacao","equipamento","contrato","usuario"],"kind":["tipo","tipo pessoa","pf pj","categoria","tipo equipamento"],"document":["documento","cpf","cnpj","cpf cnpj"],"email":["email","e mail","correio"],"phone":["telefone","celular","whatsapp","fone"],"street":["endereco","rua","logradouro"],"postal_code":["cep"],"state":["uf","estado"],"site_id":["local","unidade","id local","local atendimento"],"customer_id":["cliente","id cliente","cnpj cliente","cpf cliente"],"customer_ref":["cliente","empresa","cnpj cliente","cpf cliente"],"equipment_id":["equipamento","id equipamento","serial","numero de serie"],"role":["perfil","funcao","perfil padrao"],"roles":["perfis","perfis adicionais"],"monthly":["valor","mensalidade","valor mensal"],"starts":["inicio","data inicio","vigencia inicio"],"ends":["fim","data fim","vigencia fim"],"next_date":["proxima preventiva","proxima manutencao"],"interval_days":["periodicidade","intervalo","dias"],"serial":["serie","serial","numero serie"],"brand":["marca","fabricante"],"location":["local instalacao"],"trade_name":["fantasia"]}
class Inspect(BaseModel):
    content:str=Field(repr=False)
    format:str
class GuidedRow(BaseModel):
    line:int=Field(ge=2,le=1001)
    values:dict[str,str]=Field(default_factory=dict,max_length=35)
class GuidedBatch(BaseModel):
    rows:list[GuidedRow]=Field(min_length=1,max_length=1000)
    confirm:bool=False
    skip_duplicates:bool=False
    update_lines:list[int]=Field(default_factory=list,max_length=1000)
def response(data):return JSONResponse(data,headers={"Cache-Control":"no-store"})
@router.post("/{resource}/import/inspect")
def inspect(resource:str,body:Inspect,u=Depends(operational)):
    permission(resource,u)
    try:
        if len(body.content)>2800000:raise ValueError()
        raw=base64.b64decode(body.content,validate=True)
        if len(raw)>MAX_BYTES:raise ValueError()
        if body.format=="csv":
            try:t=raw.decode("utf-8-sig")
            except UnicodeDecodeError:t=raw.decode("cp1252")
            try:dialect=csv.Sniffer().sniff(t[:8192],delimiters=",;\t")
            except csv.Error:dialect=csv.excel
            data=list(csv.reader(io.StringIO(t),dialect))
        elif body.format=="xlsx":
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                if len(z.infolist())>100 or sum(x.file_size for x in z.infolist())>20*1024*1024 or any("vbaProject" in x.filename for x in z.infolist()):raise ValueError()
            wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=False,keep_links=False)
            try:
                ws=wb["Importação"] if "Importação" in wb.sheetnames else wb[wb.sheetnames[0]]
                if (ws.max_row or 0)>max_rows(resource)+1 or (ws.max_column or 0)>50:raise ValueError()
                data=[]
                for row in ws.iter_rows(max_row=max_rows(resource)+1,max_col=min(ws.max_column or 50,50)):
                    if any(getattr(x,"data_type",None)=="f" for x in row):raise HTTPException(422,"Remova as fórmulas antes de importar.")
                    data.append([x.value.date().isoformat() if isinstance(x.value,datetime) else x.value.isoformat() if isinstance(x.value,date) else "" if x.value is None else str(x.value) for x in row])
            finally:wb.close()
        else:raise ValueError()
        while data and not any(str(v).strip() for v in data[-1]):data.pop()
        if len(data)<2 or len(data)>max_rows(resource)+1 or len(data[0])>50 or any(len(r)>len(data[0]) for r in data):raise ValueError()
    except HTTPException:raise
    except Exception:raise HTTPException(422,"Arquivo inválido, sem registros ou acima do limite. Use XLSX/CSV com cabeçalho na primeira linha.")
    columns=[str(v).strip() or f"Coluna {i+1}" for i,v in enumerate(data[0])]
    fields=headers_for(resource);suggestions=[];used=set()
    for col in columns:
        n=norm(col)
        direct=[k for k,label in fields if n in (norm(k),norm(label))]
        fallback=[k for k,_ in fields if n in {norm(v) for v in ALIASES.get(k,[])}]
        k=next((x for x in direct+fallback if x not in used),"");suggestions.append(k);used.add(k)
    rows=[]
    for line,r in enumerate(data[1:],2):
        if not any(str(v).strip() for v in r):continue
        values=[str(v)[:4000] for v in r]+[""]*(len(columns)-len(r))
        # Never echo recognized password columns into the guided importer.
        if resource=="users":
            for i,col in enumerate(columns):
                if any(x in norm(col) for x in ("senha","password","passwd")):values[i]=""
        rows.append({"line":line,"cells":values})
    if not rows:raise HTTPException(422,"Nenhum registro preenchido")
    return response({"columns":columns,"rows":rows,"suggestions":suggestions,"fields":[{"key":k,"label":v,"required":k in REQUIRED[resource]} for k,v in fields]})
def resolve(v,rows,label,extra=()):
    v=str(v or "").strip()
    if not v:return None
    exact=[r for r in rows if str(r["id"])==v]
    matches=exact or [r for r in rows if norm(r["name"])==norm(v) or any(r.get(k) and norm(r[k])==norm(v) for k in extra)]
    if len(matches)!=1:raise ValueError(label+": "+("ambíguo; escolha um ID" if matches else "não localizado"))
    return matches[0]["id"]
def references(c,cid):
    return {"customers":c.execute("SELECT id,name,document FROM customers WHERE company_id=%s",(cid,)).fetchall(),"sites":c.execute("SELECT id,name,customer_id FROM sites WHERE company_id=%s",(cid,)).fetchall(),"equipment":c.execute("SELECT id,name,site_id,serial FROM equipment WHERE company_id=%s",(cid,)).fetchall(),"types":sorted(set(defaults)|{r["name"] for r in c.execute("SELECT name FROM catalog WHERE company_id=%s AND category='equipment'",(cid,)).fetchall()})}
@router.get("/{resource}/import/references")
def reference_list(resource:str,u=Depends(operational)):
    permission(resource,u)
    with db() as c:
        refs=references(c,u["company_id"]) if resource in ("equipment","contracts") else {}
        if resource=="users":refs["profiles"]=[{"id":k,"name":v["name"]} for k,v in available_profiles(c,u["company_id"]).items()]
    return response(refs)
@router.get("/{resource}/import/history")
def history(resource:str,u=Depends(operational)):
    permission(resource,u)
    with db() as c:
        rows=c.execute("SELECT h.id,h.created_at,h.total,h.imported,h.updated,h.skipped,u.name AS actor FROM import_history h JOIN users u ON u.id=h.user_id WHERE h.company_id=%s AND h.resource=%s ORDER BY h.id DESC LIMIT 50",(u["company_id"],resource)).fetchall()
    return [{**r,"created_at":r["created_at"].isoformat()} for r in rows]
@router.post("/{resource}/import/guided")
def guided(resource:str,batch:GuidedBatch,u=Depends(operational)):
    permission(resource,u)
    if len(batch.rows)>max_rows(resource) or len({r.line for r in batch.rows})!=len(batch.rows):raise HTTPException(422,"Limite de registros ou linhas repetidas")
    if batch.update_lines and resource!="customers":raise HTTPException(422,"Atualização seletiva disponível somente para clientes")
    fields=FIELDS[resource];accepted={k for k,_ in headers_for(resource)}
    prepared=[];errors=[]
    with db() as c:
        refs=references(c,u["company_id"]) if resource in ("equipment","contracts") else {}
        profiles=[{"id":k,"name":v["name"]} for k,v in available_profiles(c,u["company_id"]).items()] if resource=="users" else []
    for row in batch.rows:
        values={k:str(v).strip() for k,v in row.values.items() if k in accepted}
        try:
            if any(len(v)>4000 for v in values.values()):raise ValueError("Campo acima do limite")
            if resource in ("equipment","contracts"):
                customer=resolve(values.get("customer_id") or values.get("customer_ref"),refs["customers"],"Cliente",("document",))
                sites=[r for r in refs["sites"] if not customer or r["customer_id"]==customer]
                site=resolve(values.get("site_id"),sites,"Local")
                values["site_id"]=str(site or "")
                if resource=="contracts":
                    if not customer:raise ValueError("Cliente obrigatório")
                    values["customer_id"]=str(customer)
                    values["equipment_id"]=str(resolve(values.get("equipment_id"),[r for r in refs["equipment"] if r["site_id"]==site],"Equipamento",("serial",)) or "")
                else:
                    matches=[v for v in refs["types"] if norm(v)==norm(values.get("kind"))]
                    if len(matches)==1:values["kind"]=matches[0]
            if resource=="customers":
                v=norm(values.get("kind"));values["kind"]={"pessoafisica":"PF","fisica":"PF","pf":"PF","pessoajuridica":"PJ","juridica":"PJ","pj":"PJ"}.get(v,values.get("kind",""))
            if resource=="users":
                values["role"]=str(resolve(values.get("role"),profiles,"Perfil padrão") or "")
                values["roles"]=";".join(str(resolve(v,profiles,"Perfil adicional")) for v in re.split(r"[;,]",values.get("roles","")) if v.strip())
                values["password"]=secrets.token_urlsafe(20)
            # Reuse the strict legacy parser; explicitly force strings to avoid formula injection.
            for k,label in fields:
                if k in REQUIRED[resource] and not values.get(k):raise ValueError(label+": obrigatório")
            prepared.append((row.line,values))
        except ValueError as e:errors.append((row.line,None,str(e)))
    if prepared:
        wb=Workbook();ws=wb.active;ws.title="Importação";ws.append([label for _,label in fields])
        for _,v in prepared:
            ws.append([v.get(k,"") for k,_ in fields])
            for cell in ws[ws.max_row]:cell.data_type="s"
        out=io.BytesIO();wb.save(out)
        parsed=parse(resource,base64.b64encode(out.getvalue()).decode())
        errors.extend((prepared[n-2][0],r,e) for n,r,e in parsed)
    result=process_rows(resource,sorted(errors,key=lambda r:r[0]),batch.confirm,u,batch.skip_duplicates,True,batch.update_lines)
    return response(result)
