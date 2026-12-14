# Mundo OS · edição SerSeguro 1.1.0

Esta branch deriva da versão Full (main, commit 601ce2cdeba910f84ccbae69bf01915d747a6074). Não mesclar as personalizações comerciais em main automaticamente.

- Operador entra em Ordens de serviço, sem Visão geral. As APIs de Visão geral retornam 403; Agenda permanece disponível.
- A abertura interna permite cadastrar cliente na base geral, sem sair da esteira. A gravação do cliente ocorre imediatamente, mesmo se a OS for posteriormente cancelada.
- A abertura e edição da OS e a abertura no portal não exigem seleção de unidade. A OS registra uma cópia do endereço cadastral do cliente. Equipamentos continuam associados aos seus locais internos, garantindo integridade; se não existir local, cria-se um registro interno automaticamente.
- Cadastros gerais, contratos, importações, equipamentos, integrações que especificam local e OS históricas mantêm seus vínculos. O endereço histórico das OS anteriores não é reescrito.
- Se não houver endereço cadastral, a OS informa essa ausência; completar o cadastro geral antes da visita é recomendado.

## Atualização
```bash
cd /opt/mundo-os-app
sh scripts/backup.sh
git status --short
git fetch origin
git switch -c serseguro --track origin/serseguro
docker compose up -d --build
curl -fsS http://localhost:8092/api/health
docker compose exec -T api python -m app.homologation
```

O teste de homologação gera empresas e dados fictícios. Revisar também o fluxo no navegador com os perfis Operador e Administrador e no portal. Não executar em uma instalação destinada a outro cliente.
