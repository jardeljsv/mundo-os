# Mundo OS 0.9.0
Base de autenticação e administração multiempresa. Homologação somente.
Atualize: docker compose up -d --build.
Crie a primeira empresa e administrador: docker compose exec api python -m app.bootstrap
Cada execução cria uma nova empresa; e-mails são únicos. Administradores gerenciam somente sua empresa. Sessões de 8h em memória do frontend, revogáveis no banco. Senhas PBKDF2.
HTTP não protege credenciais em trânsito. Restrinja a porta 8092 ao IP autorizado ou configure HTTPS antes de inserir dados reais. Não há recuperação de senha, edição/desativação de usuário, auditoria completa ou módulos de OS nesta versão. Migração inicial idempotente no startup; Alembic ainda não integrado.

Cadastros operacionais: clientes PF/PJ, locais, equipamentos e catálogo. Admin e supervisor escrevem registros; demais perfis consultam. Catálogo editável por inclusão apenas pelo admin. Não há exclusão nesta versão. Indicadores consultam o banco. 

## 0.9.0 — fluxo integrado (homologação)
Admin/supervisor abrem e distribuem OS. Técnico atribuído inicia e coleta assinatura manuscrita (PNG) e solução. Supervisor aprova ou devolve. Financeiro registra valores, desconto, vencimento e recebimento. Relatórios CSV e auditoria de eventos da OS. WhatsApp via link manual, e-mail via SMTP STARTTLS (configure SMTP_HOST, SMTP_PORT, SMTP_FROM, SMTP_USER, SMTP_PASSWORD no .env). Não há emissão fiscal, integração bancária, assinatura certificada, confirmação de WhatsApp, auditoria de todos os cadastros ou testes de produção. Use HTTPS antes de dados reais.

## 0.9.1
Coleta obrigatória de duas assinaturas manuscritas nas novas soluções técnicas. PDF autenticado por OS, com identificação, solução, assinaturas e aprovação. OS anteriores permanecem intactas e mostram assinatura não registrada quando ausente. Devolução ao técnico exige novas assinaturas.

## Comunicação por empresa
Menu Administração > Comunicação, exclusivo do admin. Configure SMTP (465 SSL ou 587 STARTTLS), número de WhatsApp, modo manual ou Meta Cloud (Phone Number ID e token). O número é validado contra a Meta no envio. Mensagens livres exigem janela de atendimento de 24h; templates não implementados. O modo manual usa a conta do navegador e não confirma envio. Credenciais criptografadas com chave derivada de DB_PASSWORD; preserve a senha do banco ou reconfigure credenciais após rotação. SMTP usa allowlist SMTP_ALLOWED_HOSTS; outros servidores exigem inclusão no .env da VPS. Configuração SMTP legada de ambiente não é compartilhada entre empresas: cadastre no menu. Use HTTPS.

Versão 0.9.2: configurações de comunicação por empresa.

## 0.9.3
Administração > Empresa: identificação fiscal, contatos, endereço e logomarca PNG/JPG. Dados atuais da empresa aparecem nos PDFs de OS, inclusive anteriores quando gerados novamente. Migração aditiva preserva cadastros; não há snapshot histórico do cabeçalho.

## 0.9.4
Cadastro ampliado de clientes: identificação, contatos, endereço cadastral/de cobrança e observações; locais de atendimento permanecem independentes. PDFs exibem documento e contatos do cliente. Campos novos opcionais e migração aditiva.

## 0.9.5
Equipamentos: escolha do cliente, filtro de locais por cliente, seleção automática de unidade única e criação de local no formulário (com opção de aproveitar endereço cadastral). O vínculo persistido continua sendo site_id; pesquisa inclui nome de cliente/unidade.

## 1.1.0 — homologação integrada
Agenda em lista por dia, indicadores operacionais, fotos JPEG/PNG, checklist, materiais consumidos com baixa de estoque, orçamento registrado pelo operador, contratos por local com recorrência em dias (scheduler), garantia por OS, portal por link temporário revogável e QR de identificação. Backup: `sh scripts/backup.sh` (inclui fotos no banco). Para automatizar, agende cron `0 2 * * * cd /opt/mundo-os-app && sh scripts/backup.sh`. Não há envio automático de cobrança de contratos, emissão fiscal, aprovação autônoma de orçamento pelo cliente, calendário gráfico, leitura nativa de QR nesta entrega. Homologação e HTTPS pendentes; não use links ou dados reais em HTTP.

Portal solicitante: admin/supervisor criam conta vinculada ao cliente, acesso /portal com e-mail/senha, ou link temporário. Solicitação cria OS aberta, com origem portal e nome informado pelo solicitante. Limite de 10 por cliente em 24h. Sem envio automático de mensagens. HTTPS obrigatório para uso real.
