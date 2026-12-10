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
