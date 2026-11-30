# WhatsApp por QR code (aparelho conectado)

Liga o WhatsApp de um celular ao ERP do mesmo jeito que o WhatsApp Web: você lê um QR code e o
serviço passa a receber e enviar as mensagens daquele número. Não precisa de conta na Meta, de
modelos aprovados nem da regra das 24 horas da API oficial.

A API oficial continua disponível no ERP. Em **Administração → WhatsApp** você escolhe a forma de
conexão e pode voltar para a API oficial quando quiser.

## Antes de começar: riscos

- **Use um número dedicado**, não o principal do escritório. Os termos do WhatsApp não permitem
  clientes que não sejam os aplicativos oficiais. A Meta pode bloquear o número, principalmente se
  houver muitas mensagens automáticas ou denúncias de spam.
- O serviço usa a biblioteca [Baileys](https://github.com/WhiskeySockets/Baileys) (versão fixa no
  `package.json`). Quando o WhatsApp muda o protocolo, pode ser preciso atualizá-la.
- A sessão do WhatsApp fica guardada no banco (tabelas `wa_gateway_*`). Quem tem acesso ao banco
  consegue usar o número: mantenha o acesso restrito.

## Publicar no Render (plano gratuito)

1. **New → Web Service** e escolha este repositório.
   - **Root Directory**: `deploy/whatsapp-qr`
   - **Runtime**: Node · **Build Command**: `npm ci` · **Start Command**: `npm start`
   - **Instance type**: Free
   - **Auto-Deploy**: desligado. A publicação é manual, como nos outros serviços.
2. Em **Environment**, crie as variáveis:
   - `DATABASE_URL`: um Postgres para guardar a sessão. Pode ser o mesmo banco do ERP, já que as
     tabelas do serviço começam com `wa_gateway_`. **Use o banco do DEV para o serviço do DEV e o
     da produção para o da produção.** Nunca cruze os dois.
   - `GATEWAY_TOKEN`: uma senha longa e aleatória (24 caracteres ou mais). A tela do ERP sugere uma.
   - `ERP_WEBHOOK_URL`: o endereço mostrado na tela do ERP. Ele termina em `/api/crm/whatsapp/qrcode/webhook/`.
3. Clique em **Deploy**. Copie o endereço do serviço, por exemplo `https://whatsapp-qr-xxxx.onrender.com`.
4. No ERP, em **Administração → WhatsApp**, escolha **Celular conectado por QR code**, informe o
   endereço e a mesma senha e salve.
5. Clique em **Gerar QR code**. No celular, abra **WhatsApp → Aparelhos conectados → Conectar um
   aparelho** e leia o código. Em alguns segundos aparece "Conectado".

## Como fica no ar no plano gratuito

- **Sem perder a conexão nos reinícios**: a sessão fica no Postgres, então, quando o Render
  reinicia o serviço, ele reconecta sozinho, sem novo QR code.
- **Sem "dormir"**: o Render gratuito desliga serviços sem visitas por 15 minutos. O serviço chama o
  próprio endereço a cada 10 minutos para continuar acordado (`MANTER_ACORDADO=0` desliga isso).
- **Horas grátis**: o Render dá **750 horas por mês por conta**, somando todos os serviços gratuitos.
  Este serviço ligado o mês inteiro gasta cerca de 720. O que sobra pode não bastar para outros
  serviços gratuitos que fiquem muito tempo ligados, como o ERP do DEV. Se as horas acabarem, o
  Render suspende os serviços gratuitos até o mês seguinte. Fique de olho em
  **Billing → Free usage**.
- **Fila de entrega**: se o ERP estiver fora do ar ou "acordando", as mensagens ficam na tabela
  `wa_gateway_fila` e são reenviadas a cada 30 segundos, na ordem.
- O celular pode ficar desligado por alguns dias. Se passar umas duas semanas sem abrir o WhatsApp
  nele, o próprio WhatsApp desconecta os aparelhos conectados, e aí é preciso ler o QR de novo.

## O que é repassado ao ERP

- Mensagens de conversas individuais: texto, imagem, áudio, vídeo, documento, figurinha,
  localização, contato e reação. Grupos e status são ignorados.
- Status das mensagens enviadas: enviada, entregue e lida.
- Avisos de conexão (conectado, desconectado pelo celular, possível bloqueio).

As mensagens que você mandar pelo próprio celular não aparecem no ERP. Só aparece o que for enviado
pelo ERP.

## Rotas (para referência)

Todas, menos `/saude`, exigem `Authorization: Bearer <GATEWAY_TOKEN>`.

| Rota | O que faz |
| --- | --- |
| `GET /saude` | Responde `ok` (usado para manter acordado) |
| `GET /status` | `{status, qr, numero, nome, detalhe}`; `qr` é uma imagem `data:` |
| `POST /conectar` | Começa a conexão e gera o QR code (válido por 3 minutos) |
| `POST /desconectar` | Desconecta o celular e apaga a sessão |
| `POST /enviar` | `{telefone, texto}` ou `{telefone, arquivo (base64), mime, nome, tipo, texto}` |
| `POST /lida` | `{telefone, id}`: marca a mensagem como lida (✓✓ azul) |
| `GET /midia/<id>` | Baixa o arquivo de uma mensagem recebida |

## Testes

```bash
cd deploy/whatsapp-qr && npm ci && npm test
```
