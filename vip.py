import asyncio, json, logging, time
import discord
import db

lock = asyncio.Lock()          # serialises redeem, expiry, removal and channel creation
log = logging.getLogger("vip")
attempts: dict[int, list[float]] = {}

def text(name, **values):
    out = db.get(name).replace("\\n", "\n")
    for k, v in values.items():
        out = out.replace("{" + k + "}", str(v))
    return out[:2000]

async def audit(guild, message):
    cid = db.get("log_channel")
    channel = guild.get_channel(int(cid)) if cid else None
    if channel:
        try:
            await channel.send(message[:2000], allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("falha ao enviar log")

async def fetch_member(guild, user_id):
    try:
        return guild.get_member(user_id) or await guild.fetch_member(user_id)
    except discord.NotFound:
        return None

async def create_call(member, category_id, user_limit, allowed_ids=()):
    from ui import CallLauncher
    guild = member.guild
    category = guild.get_channel(category_id)
    if not isinstance(category, discord.CategoryChannel):
        raise RuntimeError("A categoria do produto não existe mais.")
    P = discord.PermissionOverwrite
    overwrites = {
        guild.default_role: P(view_channel=True, connect=False),
        member: P(view_channel=True, connect=True, speak=True),
        guild.me: P(view_channel=True, connect=True, manage_channels=True, move_members=True,
                    send_messages=True, embed_links=True),
    }
    for uid in allowed_ids:
        other = await fetch_member(guild, uid)
        if other:
            overwrites[other] = P(view_channel=True, connect=True)
    channel = await guild.create_voice_channel(
        f"👑 {member.display_name}"[:100], category=category,
        user_limit=user_limit, overwrites=overwrites)
    try:
        await channel.send(f"{member.mention}, controle sua call aqui:", view=CallLauncher())
    except discord.HTTPException:
        log.warning("call criada, mas o painel não pôde ser enviado")
    return channel

def throttled(user_id):
    now = time.time()
    attempts[user_id] = [t for t in attempts.get(user_id, []) if now - t < 600]
    return len(attempts[user_id]) >= 5

async def redeem(member, code):
    async with lock:
        if throttled(member.id):
            return "Muitas tentativas erradas. Espere 10 minutos."
        key, error = db.check_key(code)
        if error:
            attempts[member.id].append(time.time())
            return text(error, user=member.mention)
        old = next((g for g in db.grants_of(member.id) if g["product_id"] == key["product_id"]), None)
        now = int(time.time())
        if old and old["expires"] is None:
            return "Você já tem esse VIP permanente. A key não foi consumida."
        expires = db.new_expiry(old["expires"] if old else None, key["duration"], now)
        channel_id = old["channel_id"] if old else None
        created = None
        added_role = None
        try:
            if key["kind"] == "cargo":
                role = member.guild.get_role(key["role_id"])
                if not role:
                    return "O cargo desse produto não existe mais. Avise um admin; a key não foi consumida."
                if role not in member.roles:
                    await member.add_roles(role, reason="Key VIP")
                    added_role = role
            elif not (channel_id and member.guild.get_channel(channel_id)):
                created = await create_call(member, key["category_id"], key["user_limit"],
                                            db.allowed(old) if old else ())
                channel_id = created.id
        except (discord.HTTPException, RuntimeError) as e:
            log.exception("entrega falhou")
            await audit(member.guild, f"⚠️ Entrega falhou para {member.mention}: {e}")
            return "Não consegui entregar o VIP. A key não foi consumida; avise um admin."
        try:
            db.commit_redeem(key["code"], member.id, old["id"] if old else None,
                             key["product_id"], expires, channel_id)
        except Exception:
            if created:
                await created.delete()
            if added_role:
                await member.remove_roles(added_role)
            raise
    await audit(member.guild, f"🔑 {member.mention} resgatou **{key['name']}** (`…{key['code'][-4:]}`)")
    return text("msg_sucesso", user=member.mention, produto=key["name"], expira=db.stamp(expires))

async def end_grant(guild, g):
    """Caller holds the lock. The grant stays active if Discord refuses, so it is retried."""
    member = await fetch_member(guild, g["user_id"])
    if g["kind"] == "cargo":
        shared = any(o["id"] != g["id"] and o["kind"] == "cargo" and o["role_id"] == g["role_id"]
                     for o in db.grants_of(g["user_id"]))
        role = guild.get_role(g["role_id"])
        if member and role and not shared and role in member.roles:
            await member.remove_roles(role, reason="VIP encerrado")
    else:
        channel = guild.get_channel(g["channel_id"]) if g["channel_id"] else None
        if channel:
            await channel.delete(reason="VIP encerrado")
    db.q("UPDATE grants SET active=0 WHERE id=?", g["id"])
    if member:
        try:
            await member.send(text("msg_fim", user=member.mention, produto=g["name"]))
        except discord.HTTPException:
            pass
    await audit(guild, f"⌛ VIP **{g['name']}** de <@{g['user_id']}> encerrado")

async def expire_due(guild):
    async with lock:
        for row in db.q("SELECT id FROM grants WHERE active=1 AND expires IS NOT NULL AND expires<=?",
                        int(time.time())):
            g = db.grant(row["id"])
            try:
                if g:
                    await end_grant(guild, g)
            except discord.HTTPException:
                log.exception("expiração falhou, tentando de novo depois")

def save_allowed(grant_id, ids):
    db.q("UPDATE grants SET allowed=? WHERE id=?", json.dumps(sorted(ids)), grant_id)
