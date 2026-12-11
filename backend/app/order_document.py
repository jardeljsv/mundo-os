"""Institutional, print-ready service order PDF."""
import base64,io
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, Table, TableStyle, KeepTogether
from PIL import Image as PILImage

NAVY=colors.HexColor("#102638")
TEAL=colors.HexColor("#087e76")
INK=colors.HexColor("#183044")
MUTED=colors.HexColor("#546879")
LINE=colors.HexColor("#D9E3E9")
LIGHT=colors.HexColor("#F3F7F8")
STATUS={"open":"Aberta","assigned":"Distribuída","in_progress":"Em atendimento","review":"Aguardando aprovação","finance":"Aprovada - financeiro","billed":"A receber","paid":"Recebida"}
KINDS={"corretiva":"Manutenção corretiva","preventiva":"Manutenção preventiva","instalacao":"Instalação","vistoria":"Vistoria"}
PRIORITIES={"baixa":"Baixa","normal":"Normal","alta":"Alta","urgente":"Urgente"}

def render_order(i,row,info):
    out=io.BytesIO()
    width=A4[0]-72
    doc=SimpleDocTemplate(out,pagesize=A4,leftMargin=36,rightMargin=36,topMargin=36,bottomMargin=44,title=f"Ordem de serviço {i:06d}",author=info.get("company") or "Mundo OS")
    styles={
        "name":ParagraphStyle("name",fontName="Helvetica-Bold",fontSize=15,leading=18,textColor=NAVY),
        "small":ParagraphStyle("small",fontName="Helvetica",fontSize=8,leading=10,textColor=MUTED,splitLongWords=1),
        "title":ParagraphStyle("title",fontName="Helvetica-Bold",fontSize=18,leading=21,textColor=colors.white),
        "white":ParagraphStyle("white",fontName="Helvetica",fontSize=10,leading=13,textColor=colors.white),
        "heading":ParagraphStyle("heading",fontName="Helvetica-Bold",fontSize=10,leading=13,textColor=TEAL,spaceBefore=9,spaceAfter=5,keepWithNext=True),
        "body":ParagraphStyle("body",fontName="Helvetica",fontSize=9.5,leading=13,textColor=INK,splitLongWords=1),
        "label":ParagraphStyle("label",fontName="Helvetica-Bold",fontSize=7.5,leading=10,textColor=MUTED),
        "value":ParagraphStyle("value",fontName="Helvetica",fontSize=9.5,leading=12,textColor=INK,splitLongWords=1),
        "sign":ParagraphStyle("sign",fontName="Helvetica-Bold",fontSize=9.5,leading=12,textColor=INK,alignment=1),
        "center":ParagraphStyle("center",fontName="Helvetica",fontSize=8,leading=11,textColor=MUTED,alignment=1),
    }
    def txt(v,empty="Não informado"):
        return escape(str(v if v not in (None,"") else empty)).replace("\n","<br/>")
    def p(v,style="body"):return Paragraph(txt(v),styles[style])
    def datefmt(v):return v.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y às %H:%M") if v else "Não registrado"
    def image(data,w,h):
        if not data:return None
        try:
            raw=base64.b64decode(data.split(",",1)[1],validate=True)
            with PILImage.open(io.BytesIO(raw)) as im:
                if im.width*im.height>16000000:return None
                im.thumbnail((1200,600))
                buf=io.BytesIO();im.convert("RGBA").save(buf,"PNG");buf.seek(0)
            obj=Image(buf);obj._restrictSize(w,h);obj.hAlign="CENTER";return obj
        except (ValueError,OSError,IndexError,PILImage.DecompressionBombError):return None
    def section(s):return Paragraph(s,styles["heading"])
    def fields(items,cols=2):
        cells=[]
        for label,value in items:cells.append([Paragraph(txt(label),styles["label"]),Paragraph(txt(value),styles["value"])])
        while len(cells)%cols:cells.append("")
        table=Table([cells[x:x+cols] for x in range(0,len(cells),cols)],colWidths=[width/cols]*cols,hAlign="LEFT")
        table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,-1),LIGHT),("BOX",(0,0),(-1,-1),0.6,LINE),("INNERGRID",(0,0),(-1,-1),0.4,LINE),("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),9),("RIGHTPADDING",(0,0),(-1,-1),9),("TOPPADDING",(0,0),(-1,-1),6),("BOTTOMPADDING",(0,0),(-1,-1),6)]))
        return table
    def paragraph_block(label,value):
        return [section(label),p(value or "Não registrado")]
    logo=image(info.get("logo"),136,80)
    identity=[p(info.get("company"),"name")]
    legal=info.get("legal_name")
    if legal and legal!=info.get("company"):identity.append(p(legal,"small"))
    identification=" | ".join(f"{label}: {info[key]}" for label,key in [("CNPJ/CPF","tax_id"),("IE","state_registration"),("IM","municipal_registration")] if info.get(key))
    if identification:identity.append(p(identification,"small"))
    contact=" | ".join(str(info[k]) for k in ("phone","email","website") if info.get(k))
    if contact:identity.append(p(contact,"small"))
    address=", ".join(str(info[k]) for k in ("street","street_number","complement","district","city","state","postal_code") if info.get(k))
    if address:identity.append(p(address,"small"))
    header=Table([[logo,identity]],colWidths=[150,width-150]) if logo else Table([[identity]],colWidths=[width])
    header.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"MIDDLE"),("LEFTPADDING",(0,0),(-1,-1),0),("RIGHTPADDING",(0,0),(-1,-1),8),("BOTTOMPADDING",(0,0),(-1,-1),9)]))
    banner=Table([[p(f"ORDEM DE SERVIÇO  #{i:06d}","title"),p(STATUS.get(row["status"],row["status"]),"white")]],colWidths=[width*.64,width*.36])
    banner.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,-1),NAVY),("VALIGN",(0,0),(-1,-1),"MIDDLE"),("LEFTPADDING",(0,0),(-1,-1),12),("RIGHTPADDING",(0,0),(-1,-1),12),("TOPPADDING",(0,0),(-1,-1),11),("BOTTOMPADDING",(0,0),(-1,-1),11)]))
    story=[header,banner,section("01  |  IDENTIFICAÇÃO DO ATENDIMENTO"),fields([
        ("Cliente",info.get("customer")),("CPF / CNPJ",info.get("customer_document")),
        ("Local de atendimento",info.get("site")),("Endereço do atendimento",info.get("address")),
        ("Contato responsável",info.get("customer_contact")),("Telefone / e-mail"," | ".join(str(info[k]) for k in ("customer_phone","customer_email") if info.get(k))),
        ("Equipamento",info.get("equipment") or row.get("requested_equipment_type")),("Técnico responsável",info.get("technician")),
        ("Tipo de atendimento",KINDS.get(row.get("kind"),row.get("kind"))),("Prioridade",PRIORITIES.get(row.get("priority"),row.get("priority"))),
        ("Abertura",datefmt(row.get("created_at"))),("Agendamento",datefmt(row.get("scheduled_at"))),
        ("Início da execução",datefmt(row.get("started_at"))),("Término da execução",datefmt(row.get("finished_at")))
    ])]
    story.extend(paragraph_block("02  |  SERVIÇO SOLICITADO",row.get("title")))
    story.extend(paragraph_block("03  |  DESCRIÇÃO DA SOLICITAÇÃO",row.get("description")))
    story.extend(paragraph_block("04  |  SOLUÇÃO TÉCNICA",row.get("solution")))
    if row.get("visit_note"):story.extend(paragraph_block("OBSERVAÇÕES DA VISITA",row["visit_note"]))
    material_rows=info.get("materials") or []
    money=lambda v:"R$ "+format(v or 0,",.2f").replace(",","_").replace(".",",").replace("_",".")
    if material_rows:
        show=info.get("show_values")
        heads=["Material / produto","Qtd."]+(["Unitário","Subtotal"] if show else [])
        cells=[[p(k,"label") for k in heads]]
        for r in material_rows:
            cells.append([p(r["name"]),p(r["quantity"])]+([p(money(r["unit_price"])),p(money(r["quantity"]*r["unit_price"]))] if show else []))
        tab=Table(cells,colWidths=[width*.55,width*.15,width*.15,width*.15] if show else [width*.78,width*.22],repeatRows=1)
        tab.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),LIGHT),("GRID",(0,0),(-1,-1),.4,LINE),("VALIGN",(0,0),(-1,-1),"TOP")]))
        story.extend([section("05  |  MATERIAIS UTILIZADOS"),tab])
    q=info.get("quote");b=info.get("billing")
    if info.get("show_values") and (b or (q and q["status"]=="approved")):
        gross=b["amount"] if b else q["labor"]+q["materials"]
        discount=b["discount"] if b else q["discount"]
        values=[("Valor bruto",money(gross)),("Desconto",money(discount)),("Total líquido",money(gross-discount))]
        if q and q["status"]=="approved":values=[("Mão de obra / serviços",money(q["labor"])),("Materiais",money(q["materials"]))]+values
        story.extend([section("RESUMO FINANCEIRO"),fields(values)])
    # Signatures are placed on the same row when possible, never separated from their labels.
    sign_cells=[]
    for label,name,signature,at in [("Técnico responsável",info.get("technician"),row.get("technician_signature"),row.get("technician_signed_at")),("Cliente responsável",row.get("signer"),row.get("signature"),row.get("signed_at"))]:
        im=image(signature,width/2-32,65)
        sign_cells.append([p(label,"sign"),Spacer(1,4),im if im else p("Assinatura não registrada","center"),Spacer(1,4),p(name,"sign"),p(datefmt(at),"center")])
    signs=Table([sign_cells],colWidths=[width/2,width/2])
    signs.setStyle(TableStyle([("BOX",(0,0),(-1,-1),.6,LINE),("INNERGRID",(0,0),(-1,-1),.6,LINE),("VALIGN",(0,0),(-1,-1),"TOP"),("TOPPADDING",(0,0),(-1,-1),8),("BOTTOMPADDING",(0,0),(-1,-1),8)]))
    story.append(KeepTogether([section("06  |  ASSINATURAS E VALIDAÇÃO"),signs,Spacer(1,5),fields([("Supervisor",info.get("supervisor")),("Data de aprovação",datefmt(row.get("approved_at")))]),Spacer(1,5),p("Assinaturas manuscritas eletrônicas; não constituem certificação digital.","small")]))
    def footer(canvas,doc):
        canvas.setStrokeColor(LINE);canvas.line(36,34,A4[0]-36,34)
        canvas.setFont("Helvetica",8);canvas.setFillColor(MUTED);canvas.drawString(36,22,f"Mundo OS | Ordem de serviço #{i:06d}")
        canvas.drawRightString(A4[0]-36,22,f"Página {doc.page}")
    doc.build(story,onFirstPage=footer,onLaterPages=footer)
    return out.getvalue()
