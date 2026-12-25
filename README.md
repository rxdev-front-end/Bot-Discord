# Bot VIP (Python 3.10+)

1. discord.com/developers/applications: crie o app, copie o token (aba Bot).
2. OAuth2 > URL Generator: escopos `bot` e `applications.commands`. Permissões: Manage Roles,
   Manage Channels, Move Members, View Channels, Send Messages, Embed Links, Attach Files, Connect.
3. No servidor, deixe o cargo do bot ACIMA dos cargos VIP.
4. Copie `.env.example` para `.env` e preencha.
5. `py -m pip install -r requirements.txt` e depois `py bot.py` (no Linux, `python3`).

Primeiro uso: `/config logs`, `/produto criar`, `/painel editar`, `/painel enviar`, `/key gerar`.
O banco é o arquivo `vip.db`; faça backup dele. Rode só uma instância do bot.
