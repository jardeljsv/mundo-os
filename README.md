# Mundo OS 0.3.0
Base de autenticação e administração multiempresa. Homologação somente.
Atualize: docker compose up -d --build.
Crie a primeira empresa e administrador: docker compose exec api python -m app.bootstrap
Cada execução cria uma nova empresa; e-mails são únicos. Administradores gerenciam somente sua empresa. Sessões de 8h em memória do frontend, revogáveis no banco. Senhas PBKDF2.
HTTP não protege credenciais em trânsito. Restrinja a porta 8092 ao IP autorizado ou configure HTTPS antes de inserir dados reais. Não há recuperação de senha, edição/desativação de usuário, auditoria completa ou módulos de OS nesta versão. Migração inicial idempotente no startup; Alembic ainda não integrado.

Cadastros operacionais: clientes PF/PJ, locais, equipamentos e catálogo. Admin e supervisor escrevem registros; demais perfis consultam. Catálogo editável por inclusão apenas pelo admin. Não há exclusão nesta versão. Indicadores consultam o banco. OS e financeiro ainda não implementados.
