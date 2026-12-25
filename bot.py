import io, logging, os, pathlib, sqlite3, time
import discord
from discord import app_commands
from discord.ext import commands, tasks
import db, vip
from ui import MainPanel, CallLauncher

env = pathlib.Path(__file__).with_name(".env")
if env.exists():
    for line in env.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

GUILD = discord.Object(id=int(os.environ["GUILD_ID"]))

class Bot(commands.Bot):
    async def setup_hook(self):
        db.init(str(pathlib.Path(__file__).with_name("vip.db")))
        self.add_view(MainPanel())
        self.add_view(CallLauncher())
        for group in (produto, key, painel, vipg, config):
            self.tree.add_command(group, guild=GUILD)
        await self.tree.sync(guild=GUILD)
        expiry.start()

bot = Bot(command_prefix=commands.when_mentioned, intents=discord.Intents.default())

@tasks.loop(seconds=30)
async def expiry():
    guild = bot.get_guild(GUILD.id)
    if guild:
        try:
            await vip.expire_due(guild)
        except Exception:
            vip.log.exception("erro no loop de expiração")

@expiry.before_loop
async def before():
    await bot.wait_until_ready()

class Admin(app_commands.Group):
    def __init__(self, name):
        super().__init__(name=name, description=f"Administrar {name}", guild_only=True,
                         default_permissions=discord.Permissions(administrator=True))

    async def interaction_check(self, itx):
        return itx.permissions.administrator

produto, key, painel, vipg, config = map(Admin, ("produto", "key", "painel", "vip", "config"))

async def say(itx, msg, **kw):
    send = itx.followup.send if itx.response.is_done() else itx.response.send_message
    await send(msg[:2000], ephemeral=True, **kw)

def find_product(name):
    return db.one("SELECT * FROM products WHERE name=? AND active=1", name)

async def product_names(itx, current):
    rows = db.q("SELECT name FROM products WHERE active=1")
    return [app_commands.Choice(name=r["name"], value=r["name"])
            for r in rows if current.lower() in r["name"].lower()][:25]

@produto.command(description="Criar produto de cargo ou call VIP")
@app_commands.describe(duracao="30d, 12h, 1d12h ou permanente", cargo="Para tipo cargo",
                       categoria="Para tipo call", limite="Vagas da call (0 = sem limite)")
@app_commands.choices(tipo=[app_commands.Choice(name=x, value=x) for x in ("cargo", "call")])
async def criar(itx, nome: app_commands.Range[str, 1, 80], tipo: str, duracao: str,
                cargo: discord.Role | None = None, categoria: discord.CategoryChannel | None = None,
                limite: app_commands.Range[int, 0, 99] = 5):
    try:
        seconds = db.parse_duration(duracao)
    except ValueError as e:
        return await say(itx, str(e))
    if tipo == "cargo":
        if not cargo or not cargo.is_assignable():
            return await say(itx, "Escolha um cargo abaixo do cargo do bot (não gerenciado, não @everyone).")
        p = cargo.permissions
        if p.administrator or p.manage_guild or p.manage_roles or p.manage_channels:
            return await say(itx, "Não vendo cargo com permissões administrativas por key.")
    elif not categoria:
        return await say(itx, "Escolha a categoria onde a call será criada.")
    try:
        db.q("INSERT INTO products(name,kind,duration,role_id,category_id,user_limit) VALUES(?,?,?,?,?,?)",
             nome, tipo, seconds, cargo.id if cargo else None, categoria.id if categoria else None, limite)
    except sqlite3.IntegrityError:
        return await say(itx, "Já existe (ou já existiu) um produto com esse nome.")
    await say(itx, f"Produto **{nome}** criado.")

@produto.command(description="Listar produtos")
async def listar(itx):
    rows = db.q("SELECT * FROM products WHERE active=1")
    await say(itx, "\n".join(
        f"**{r['name']}**: {r['kind']}, {'permanente' if r['duration'] is None else str(r['duration'] // 60) + ' min'}"
        for r in rows) or "Nenhum produto.")

@produto.command(description="Desativar produto (keys não usadas param de valer)")
@app_commands.autocomplete(nome=product_names)
async def apagar(itx, nome: str):
    p = find_product(nome)
    if not p:
        return await say(itx, "Produto não encontrado.")
    db.q("UPDATE products SET active=0 WHERE id=?", p["id"])
    await say(itx, "Produto desativado. VIPs já resgatados continuam até expirar.")

@key.command(description="Gerar keys")
@app_commands.describe(validade="Prazo para resgatar (ex: 7d). Vazio = sem prazo",
                       duracao="Troca a duração do produto só nestas keys")
@app_commands.autocomplete(nome=product_names)
async def gerar(itx, nome: str, quantidade: app_commands.Range[int, 1, 500] = 1,
                validade: str = "permanente", duracao: str | None = None):
    p = find_product(nome)
    if not p:
        return await say(itx, "Produto não encontrado.")
    try:
        valid_for = db.parse_duration(validade)
        seconds = p["duration"] if duracao is None else db.parse_duration(duracao)
    except ValueError as e:
        return await say(itx, str(e))
    codes = db.make_keys(p["id"], seconds, quantidade, valid_for)
    data = io.BytesIO("\n".join(codes).encode())
    preview = "\n".join(codes) if quantidade <= 15 else "Veja o arquivo."
    await say(itx, f"{quantidade} key(s) de **{p['name']}**:\n```\n{preview}\n```",
              file=discord.File(data, "keys.txt"))

@key.command(name="listar", description="Keys disponíveis")
async def key_listar(itx):
    rows = db.q("SELECT k.code, k.valid_until, p.name FROM keys k JOIN products p ON p.id=k.product_id "
                "WHERE k.used_by IS NULL AND p.active=1 AND (k.valid_until IS NULL OR k.valid_until>?)",
                int(time.time()))
    body = "\n".join(f"{r['code']} | {r['name']}" for r in rows)
    if not body:
        return await say(itx, "Nenhuma key disponível.")
    await say(itx, f"{len(rows)} disponíveis:", file=discord.File(io.BytesIO(body.encode()), "disponiveis.txt"))

@key.command(description="Apagar uma key ainda não usada")
async def revogar(itx, codigo: str):
    rows = db.q("DELETE FROM keys WHERE code=? AND used_by IS NULL RETURNING code", codigo.strip().upper())
    await say(itx, "Key revogada." if rows else "Key não encontrada ou já usada.")

@painel.command(description="Personalizar a embed e o botão")
async def editar(itx):
    class Form(discord.ui.Modal, title="Painel de resgate"):
        titulo = discord.ui.TextInput(label="Título", default=db.get("painel_titulo"), max_length=256)
        desc = discord.ui.TextInput(label="Descrição", style=discord.TextStyle.paragraph,
                                    default=db.get("painel_desc"), max_length=4000)
        cor = discord.ui.TextInput(label="Cor (#RRGGBB)", default=db.get("painel_cor"), max_length=7)
        imagem = discord.ui.TextInput(label="URL da imagem (opcional)", default=db.get("painel_imagem"),
                                      required=False, max_length=500)
        botao = discord.ui.TextInput(label="Texto do botão (aceita emoji)", default=db.get("painel_botao"),
                                     max_length=80)

        async def on_submit(self, i):
            try:
                if len(self.cor.value) != 7:
                    raise ValueError
                discord.Color.from_str(self.cor.value)
            except ValueError:
                return await say(i, "Cor inválida. Use #RRGGBB.")
            if self.imagem.value and not self.imagem.value.startswith("https://"):
                return await say(i, "A imagem precisa ser um link https://.")
            for name, field in (("titulo", self.titulo), ("desc", self.desc), ("cor", self.cor),
                                ("imagem", self.imagem), ("botao", self.botao)):
                db.put("painel_" + name, field.value)
            await say(i, "Salvo. Use /painel enviar para publicar.")
    await itx.response.send_modal(Form())

@painel.command(description="Publicar o painel em um canal")
async def enviar(itx, canal: discord.TextChannel):
    embed = discord.Embed(title=db.get("painel_titulo"), description=db.get("painel_desc"),
                          color=discord.Color.from_str(db.get("painel_cor")))
    if db.get("painel_imagem"):
        embed.set_image(url=db.get("painel_imagem"))
    await itx.response.defer(ephemeral=True)
    await canal.send(embed=embed, view=MainPanel())
    await say(itx, f"Painel enviado em {canal.mention}.")

@vipg.command(name="listar", description="VIPs ativos")
async def vip_listar(itx):
    rows = db.q("SELECT g.*, p.name FROM grants g JOIN products p ON p.id=g.product_id WHERE g.active=1")
    body = "\n".join(f"<@{r['user_id']}> **{r['name']}**: {db.stamp(r['expires'])}" for r in rows)
    await say(itx, body or "Nenhum VIP ativo.", allowed_mentions=discord.AllowedMentions.none())

@vipg.command(description="Encerrar o VIP de um membro")
async def remover(itx, membro: discord.User):
    await itx.response.defer(ephemeral=True)
    async with vip.lock:
        grants = db.grants_of(membro.id)
        for g in grants:
            await vip.end_grant(itx.guild, g)
    await say(itx, f"{len(grants)} VIP(s) encerrado(s).")

@vipg.command(description="Somar tempo aos VIPs ativos de um membro")
async def estender(itx, membro: discord.User, tempo: str):
    try:
        seconds = db.parse_duration(tempo)
    except ValueError as e:
        return await say(itx, str(e))
    await itx.response.defer(ephemeral=True)
    async with vip.lock:
        grants = [g for g in db.grants_of(membro.id) if g["expires"] is not None]
        for g in grants:
            db.q("UPDATE grants SET expires=? WHERE id=?",
                 db.new_expiry(g["expires"], seconds, int(time.time())), g["id"])
    await say(itx, f"{len(grants)} VIP(s) atualizado(s).")

@config.command(description="Personalizar mensagens ({user} {produto} {expira}, \\n quebra linha)")
@app_commands.choices(tipo=[app_commands.Choice(name=x, value="msg_" + x)
                            for x in ("sucesso", "invalida", "usada", "expirada", "fim")])
async def mensagem(itx, tipo: str, texto: app_commands.Range[str, 1, 1500]):
    db.put(tipo, texto)
    await say(itx, "Mensagem salva.")

@config.command(description="Canal de logs")
async def logs(itx, canal: discord.TextChannel):
    db.put("log_channel", str(canal.id))
    await say(itx, f"Logs em {canal.mention}.")

@bot.tree.error
async def on_error(itx, error):
    vip.log.error("erro em comando", exc_info=error)
    await say(itx, "Falhou. Verifique as permissões do bot e o console.")

logging.basicConfig(level=logging.INFO)
bot.run(os.environ["DISCORD_TOKEN"], log_handler=None)
