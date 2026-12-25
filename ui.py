import time
import discord
import db, vip

renames: dict[int, list[float]] = {}

class SafeView(discord.ui.View):
    async def on_error(self, itx, error, item):
        vip.log.error("erro no painel", exc_info=error)
        send = itx.followup.send if itx.response.is_done() else itx.response.send_message
        await send("Não consegui fazer isso. Verifique as permissões do bot.", ephemeral=True)

class RedeemModal(discord.ui.Modal, title="Resgatar key"):
    code = discord.ui.TextInput(label="Sua key", placeholder="VIP-XXXX-XXXX-XXXX", max_length=32)

    async def on_submit(self, itx):
        await itx.response.defer(ephemeral=True, thinking=True)
        await itx.followup.send(await vip.redeem(itx.user, self.code.value), ephemeral=True)

class MainPanel(SafeView):
    def __init__(self):
        super().__init__(timeout=None)
        self.redeem.label = db.get("painel_botao")[:80]

    @discord.ui.button(style=discord.ButtonStyle.success, custom_id="vip:redeem")
    async def redeem(self, itx, _):
        await itx.response.send_modal(RedeemModal())

    @discord.ui.button(label="👑 Meu VIP", style=discord.ButtonStyle.secondary, custom_id="vip:mine")
    async def mine(self, itx, _):
        await show_mine(itx)

async def show_mine(itx):
    grants = db.grants_of(itx.user.id)
    if not grants:
        return await itx.response.send_message("Você não tem VIP ativo.", ephemeral=True)
    lines = "\n".join(f"**{g['name']}** ({g['kind']}): {db.stamp(g['expires'])}" for g in grants[:20])
    calls = [g for g in grants if g["kind"] == "call"][:25]
    view = SafeView(timeout=300)
    if calls:
        select = discord.ui.Select(placeholder="Gerenciar uma call",
                                   options=[discord.SelectOption(label=g["name"], value=str(g["id"])) for g in calls])
        async def pick(i):
            gid = int(select.values[0])
            await i.response.send_message("Painel da sua call:", view=CallPanel(gid, i.user.id), ephemeral=True)
        select.callback = pick
        view.add_item(select)
    await itx.response.send_message(lines, view=view, ephemeral=True)

class CallLauncher(SafeView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="⚙️ Gerenciar minha call", style=discord.ButtonStyle.primary, custom_id="vip:call")
    async def manage(self, itx, _):
        g = db.one("SELECT id,user_id FROM grants WHERE channel_id=? AND active=1", itx.channel_id)
        if not g or g["user_id"] != itx.user.id:
            return await itx.response.send_message("Só o dono da call pode usar.", ephemeral=True)
        await itx.response.send_message("Painel da sua call:", view=CallPanel(g["id"], itx.user.id), ephemeral=True)

class EditModal(discord.ui.Modal):
    value = discord.ui.TextInput(label="Valor", max_length=90)

    def __init__(self, panel, field):
        super().__init__(title="Nome da call" if field == "name" else "Limite (0 = sem limite)")
        self.panel, self.field = panel, field

    async def on_submit(self, itx):
        channel = await self.panel.channel(itx)
        if not channel:
            return
        value = self.value.value.strip()
        if self.field == "limit":
            if not (value.isdecimal() and int(value) <= 99):
                return await itx.response.send_message("Digite um número de 0 a 99.", ephemeral=True)
            await itx.response.defer(ephemeral=True)
            await channel.edit(user_limit=int(value))
        else:
            now = time.time()
            recent = [t for t in renames.get(channel.id, []) if now - t < 600]
            if len(recent) >= 2:
                return await itx.response.send_message("O Discord só permite 2 nomes a cada 10 min.", ephemeral=True)
            renames[channel.id] = recent + [now]
            await itx.response.defer(ephemeral=True)
            await channel.edit(name=value)
        await itx.followup.send("Atualizado.", ephemeral=True)

    async def on_error(self, itx, error):
        await self.panel.on_error(itx, error, None)

class CallPanel(SafeView):
    def __init__(self, grant_id, owner_id):
        super().__init__(timeout=600)
        self.grant_id, self.owner_id = grant_id, owner_id

    async def interaction_check(self, itx):
        return itx.user.id == self.owner_id

    async def channel(self, itx):
        g = db.grant(self.grant_id)
        channel = itx.guild.get_channel(g["channel_id"]) if g and g["channel_id"] else None
        if not channel:
            await itx.response.send_message("Call não encontrada. Use Recriar (se o VIP estiver ativo).", ephemeral=True)
        return channel

    async def set_everyone(self, itx, **perms):
        channel = await self.channel(itx)
        if not channel:
            return
        await itx.response.defer(ephemeral=True)
        ow = channel.overwrites_for(itx.guild.default_role)
        ow.update(**perms)
        await channel.set_permissions(itx.guild.default_role, overwrite=ow)
        await itx.followup.send("Atualizado.", ephemeral=True)

    @discord.ui.button(label="✏️ Nome", row=0)
    async def rename(self, itx, _):
        await itx.response.send_modal(EditModal(self, "name"))

    @discord.ui.button(label="👥 Limite", row=0)
    async def limit(self, itx, _):
        await itx.response.send_modal(EditModal(self, "limit"))

    @discord.ui.button(label="♻️ Recriar", row=0)
    async def recreate(self, itx, _):
        await itx.response.defer(ephemeral=True)
        async with vip.lock:
            g = db.grant(self.grant_id)
            if not g or (g["expires"] is not None and g["expires"] <= time.time()):
                msg = "Esse VIP já terminou."
            elif g["channel_id"] and itx.guild.get_channel(g["channel_id"]):
                msg = "A call já existe."
            else:
                ch = await vip.create_call(itx.user, g["category_id"], g["user_limit"], db.allowed(g))
                db.q("UPDATE grants SET channel_id=? WHERE id=?", ch.id, g["id"])
                msg = f"Call criada: {ch.mention}"
        await itx.followup.send(msg, ephemeral=True)

    @discord.ui.button(label="🔒 Trancar", row=1)
    async def lock_call(self, itx, _):
        await self.set_everyone(itx, connect=False)

    @discord.ui.button(label="🔓 Abrir", row=1)
    async def unlock_call(self, itx, _):
        await self.set_everyone(itx, connect=True)

    @discord.ui.button(label="🙈 Ocultar", row=1)
    async def hide(self, itx, _):
        await self.set_everyone(itx, view_channel=False)

    @discord.ui.button(label="👁️ Mostrar", row=1)
    async def show(self, itx, _):
        await self.set_everyone(itx, view_channel=True)

    async def access(self, itx, select, grant_access):
        channel = await self.channel(itx)
        if not channel:
            return
        target = select.values[0]
        if not isinstance(target, discord.Member) or target.id in (self.owner_id, itx.guild.me.id):
            return await itx.response.send_message("Escolha outro membro do servidor.", ephemeral=True)
        await itx.response.defer(ephemeral=True)
        await channel.set_permissions(target, view_channel=grant_access, connect=grant_access)
        ids = set(db.allowed(db.grant(self.grant_id))) - {target.id}
        vip.save_allowed(self.grant_id, ids | {target.id} if grant_access else ids)
        if not grant_access and target.voice and target.voice.channel == channel:
            await target.move_to(None)
        note = "" if grant_access else " (administradores do servidor ainda conseguem entrar)"
        await itx.followup.send(f"{'Liberado' if grant_access else 'Bloqueado'}: {target.mention}{note}", ephemeral=True)

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="✅ Liberar membro", row=2)
    async def allow(self, itx, select):
        await self.access(itx, select, True)

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="⛔ Bloquear/expulsar membro", row=3)
    async def block(self, itx, select):
        await self.access(itx, select, False)
