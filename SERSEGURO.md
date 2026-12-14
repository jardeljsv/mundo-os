# Mundo OS · edição SerSeguro 1.1.0

Esta branch deriva da versão Full (main, commit 601ce2cdeba910f84ccbae69bf01915d747a6074). Não mesclar as personalizações comerciais em main automaticamente.

- Operador entra em Ordens de serviço, sem Visão geral. As APIs de Visão geral retornam 403; Agenda permanece disponível.
- A abertura interna permite cadastrar cliente na base geral, sem sair da esteira. A gravação do cliente ocorre imediatamente, mesmo se a OS for posteriormente cancelada.
- A abertura e edição da OS não exigem seleção de unidade. A OS registra uma cópia do endereço cadastral do cliente. Equipamentos continuam associados aos seus locais internos, garantindo integridade; se não existir local, cria-se um registro interno automaticamente.
- Módulo Locais de atendimento removido do menu, permissões, pesquisa, indicadores e API de cadastro. Equipamentos selecionam diretamente o cliente. A importação utiliza ID do cliente (ou nome/CPF/CNPJ no assistente). Baixe novos modelos XLSX; planilhas antigas com coluna de local não são compatíveis com o modelo estrito.
- Os vínculos internos antigos não são excluídos. As OS históricas não são reescritas; novas OS, inclusive preventivas abertas manualmente, registram o endereço cadastral. A API de integração não lista locais e permite abrir OS apenas com `customer_id` e outros dados da solicitação.
- Portal do cliente, Contratos e Checklist desativados na interface, permissões, APIs e importação. A URL /portal retorna 404, inclusive para links antigos. A geração automática de preventivas por contrato fica desativada; o serviço scheduler permanece inativo funcionalmente para facilitar atualizações sem deixar container antigo executando. Dados e anexos históricos não são apagados. OS preventivas manuais, fotos, materiais e assinaturas permanecem disponíveis.
- Se não houver endereço cadastral, a OS informa essa ausência; completar o cadastro geral antes da visita é recomendado.

## Atualização
```bash
cd /opt/mundo-os-app
sh scripts/backup.sh
git status --short
git fetch origin
git switch serseguro
git pull --ff-only origin serseguro
docker compose up -d --build
curl -fsS http://localhost:8092/api/health
docker compose exec -T api python -m app.homologation
```

O teste de homologação gera empresas e dados fictícios. Revisar também o fluxo no navegador com os perfis Operador, Técnico e Administrador. Não executar em uma instalação destinada a outro cliente.
