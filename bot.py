import os
import re
import io
import json
from datetime import datetime, timezone, timedelta
import discord
from discord import app_commands
from discord.ext import commands
from openai import OpenAI

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

ai_client = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None

JST = timezone(timedelta(hours=9))
DATA_DIR = "."
ROSTER_FILE = os.path.join(DATA_DIR, "jsoc_roster.json")
CONFIG_FILE = os.path.join(DATA_DIR, "jsoc_config.json")
OPS_FILE = os.path.join(DATA_DIR, "jsoc_ops.json")

RANKS = [
    ("☆Colonel（大佐）☆", "大佐"),
    ("☆Lieutenant Colonel（中佐）☆", "中佐"),
    ("☆Major（少佐）☆", "少佐"),
    ("☆Captain（大尉）☆", "大尉"),
    ("☆First Lieutenant（中尉）☆", "中尉"),
    ("☆Second Lieutenant（少尉）☆", "少尉"),
    ("☆Warrant Officer（准尉）☆", "准尉"),
    ("☆Sergeant Major（曹長）☆", "曹長"),
    ("☆Senior Sergeant（上級軍曹）☆", "上級軍曹"),
    ("☆Sergeant（軍曹）☆", "軍曹"),
    ("☆Corporal（伍長）☆", "伍長"),
    ("☆Lance Corporal（上等兵）☆", "上等兵"),
    ("☆Private First Class（一等兵）☆", "一等兵"),
    ("☆Private（二等兵）☆", "二等兵"),
    ("☆Recruit（新兵）☆", "新兵"),
]

UNITS = ["第1連隊", "第2連隊", "第3連隊", "第4連隊", "第1特殊作戦群", "第2特殊作戦群"]


def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default
    return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def strip_rank_prefix(name: str) -> str:
    return re.sub(r"^\[[^\]]+\]\s*", "", name).strip()


async def format_rank_nickname(rank_short: str, base_name: str) -> str:
    candidate = f"[{rank_short}] {base_name}"
    if len(candidate) <= 32:
        return candidate
    if ai_client:
        try:
            res = ai_client.chat.completions.create(
                model=OPENAI_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": "Discordのニックネーム用に、必ず先頭に指定された階級タグを付けた状態で全角半角問わず32文字以内に短縮してください。結果の文字列のみを出力してください。",
                    },
                    {
                        "role": "user",
                        "content": f"階級タグ: [{rank_short}]\n元の名前: {base_name}",
                    },
                ],
            )
            ai_nick = (res.choices[0].message.content or "").strip()
            if ai_nick and len(ai_nick) <= 32:
                return ai_nick
        except Exception:
            pass
    max_base = 32 - len(f"[{rank_short}] ")
    return f"[{rank_short}] {base_name[:max_base]}"


def build_op_embed(op_data: dict) -> discord.Embed:
    limit = op_data.get("limit", 0)
    joined = op_data.get("joined", list())
    late = op_data.get("late", list())
    absent = op_data.get("absent", list())

    limit_text = f"{len(joined)} / {limit}名" if limit > 0 else f"{len(joined)}名（上限なし）"
    embed = discord.Embed(
        title=f"🎯 作戦・訓練募集：{op_data['title']}",
        description=f"**📅 開催日時:** {op_data['datetime']}\n**👥 参加状況:** {limit_text}\n**📝 備考:** {op_data.get('note', 'なし')}",
        color=discord.Color.dark_blue(),
    )
    embed.add_field(
        name=f"✅ 参加（{len(joined)}名）",
        value="\n".join([f"・<@{uid}>" for uid in joined])[:1024] or "なし",
        inline=True,
    )
    embed.add_field(
        name=f"⚠️ 遅刻（{len(late)}名）",
        value="\n".join([f"・<@{uid}>" for uid in late])[:1024] or "なし",
        inline=True,
    )
    embed.add_field(
        name=f"❌ 欠席（{len(absent)}名）",
        value="\n".join([f"・<@{uid}>" for uid in absent])[:1024] or "なし",
        inline=True,
    )
    embed.set_footer(text=f"募集ID: {op_data['op_id']}")
    return embed


class OpRsvpView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def handle_rsvp(self, interaction: discord.Interaction, status: str):
        msg_id = str(interaction.message.id)
        ops = load_json(OPS_FILE, dict())
        op_data = ops.get(msg_id)
        if not op_data:
            await interaction.response.send_message("この募集データは見つかりませんでした。", ephemeral=True)
            return

        uid = str(interaction.user.id)
        limit = op_data.get("limit", 0)

        if status == "joined" and uid not in op_data["joined"] and limit > 0 and len(op_data["joined"]) >= limit:
            await interaction.response.send_message("⚠️ 参加人数が上限に達しています。", ephemeral=True)
            return

        for key in ("joined", "late", "absent"):
            if uid in op_data[key]:
                op_data[key].remove(uid)

        op_data[status].append(uid)
        ops[msg_id] = op_data
        save_json(OPS_FILE, ops)

        await interaction.response.edit_message(embed=build_op_embed(op_data), view=self)

    @discord.ui.button(label="✅ 参加", style=discord.ButtonStyle.success, custom_id="op_btn_join")
    async def join_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_rsvp(interaction, "joined")

    @discord.ui.button(label="⚠️ 遅刻", style=discord.ButtonStyle.secondary, custom_id="op_btn_late")
    async def late_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_rsvp(interaction, "late")

    @discord.ui.button(label="❌ 欠席", style=discord.ButtonStyle.danger, custom_id="op_btn_absent")
    async def absent_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_rsvp(interaction, "absent")


class TicketCreateModal(discord.ui.Modal, title="お問い合わせ内容の入力"):
    category_input = discord.ui.TextInput(
        label="相談種別（例：入隊相談 / 不具合報告 / 違反通報）",
        placeholder="入隊相談",
        max_length=30,
    )
    detail_input = discord.ui.TextInput(
        label="詳細内容",
        style=discord.TextStyle.paragraph,
        placeholder="できるだけ具体的に記入してください。",
        max_length=1000,
    )

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        cfg = load_json(CONFIG_FILE, dict())
        staff_role_id = cfg.get("staff_role_id")
        log_ch_id = cfg.get("log_channel_id")

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
        }
        if staff_role_id and (staff_role := guild.get_role(staff_role_id)):
            overwrites[staff_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)

        ticket_ch = await guild.create_text_channel(
            name=f"ticket-{interaction.user.name}",
            overwrites=overwrites,
            topic=f"作成者ID:{interaction.user.id}",
        )

        embed = discord.Embed(
            title=f"🎫 チケット：{self.category_input.value}",
            description=f"**作成者:** {interaction.user.mention}\n**内容:**\n{self.detail_input.value}",
            color=discord.Color.blue(),
            timestamp=datetime.now(JST),
        )
        await ticket_ch.send(
            content=f"{interaction.user.mention}" + (f" <@&{staff_role_id}>" if staff_role_id else ""),
            embed=embed,
            view=TicketControlView(),
        )
        await interaction.response.send_message(f"専用チャンネルを作成しました：{ticket_ch.mention}", ephemeral=True)

        if log_ch_id and (log_ch := guild.get_channel(log_ch_id)):
            await log_ch.send(f"📩 **チケット作成**: {interaction.user.mention} -> {ticket_ch.mention} ({self.category_input.value})")


class TicketControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="対応開始（担当宣言）", style=discord.ButtonStyle.success, custom_id="ticket_claim")
    async def claim_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(f"🛡️ {interaction.user.mention} がこのチケットの担当になりました。")

    @discord.ui.button(label="ログ保存してクローズ", style=discord.ButtonStyle.danger, custom_id="ticket_close")
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("ログを出力して5秒後にチャンネルを削除します...")
        lines = list()
        async for msg in interaction.channel.history(limit=500, oldest_first=True):
            t = msg.created_at.astimezone(JST).strftime("%Y-%m-%d %H:%M")
            lines.append(f"[{t}] {msg.author.display_name}: {msg.content}")
        transcript = "\n".join(lines) or "メッセージなし"

        cfg = load_json(CONFIG_FILE, dict())
        log_ch_id = cfg.get("log_channel_id")
        if log_ch_id and (log_ch := interaction.guild.get_channel(log_ch_id)):
            file = discord.File(io.BytesIO(transcript.encode("utf-8")), filename=f"{interaction.channel.name}.txt")
            await log_ch.send(f"🔒 **チケット終了**: {interaction.channel.name}（終了者: {interaction.user.mention}）", file=file)

        await discord.utils.sleep_until(datetime.now(timezone.utc) + timedelta(seconds=5))
        await interaction.channel.delete()


class TicketOpenView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="📩 お問い合わせ・チケット作成", style=discord.ButtonStyle.primary, custom_id="ticket_open_btn")
    async def open_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TicketCreateModal())


class RecruitModal(discord.ui.Modal, title="JSOC 入隊志願・適性審査フォーム"):
    ign = discord.ui.TextInput(label="プレイヤー名 / コールサイン", max_length=40)
    experience = discord.ui.TextInput(label="得意な兵科・経験（例：狙撃、衛生、指揮、潜入など）", max_length=100)
    motivation = discord.ui.TextInput(
        label="志望動機・希望部隊・活動時間帯",
        style=discord.TextStyle.paragraph,
        max_length=800,
    )

    async def on_submit(self, interaction: discord.Interaction):
        if ai_client is None:
            await interaction.response.send_message("OPENAI_API_KEY が未設定のためAI審査を実行できません。", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        schema_example = '{"result": "合格", "unit": "第1連隊", "rank": "新兵", "reason": "80文字以内の審査講評"}'
        prompt = (
            f"以下の入隊志願者を審査し、必ずJSON形式のみで返答してください。\n"
            f"選択肢の部隊: {', '.join(UNITS)}\n"
            f"resultは「合格」または「保留」にしてください。\n"
            f"出力フォーマット例: {schema_example}\n\n"
            f"名前: {self.ign.value}\n得意分野: {self.experience.value}\n志望動機: {self.motivation.value}"
        )

        res = ai_client.chat.completions.create(
            model=OPENAI_MODEL,
            messages=[
                {"role": "system", "content": "あなたはJSOC人事審査官です。厳正かつ的確に配属部隊を決定しJSONのみで出力します。"},
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
        )
        data = json.loads(res.choices[0].message.content)
        assigned_unit = data.get("unit", "第1連隊")
        if assigned_unit not in UNITS:
            assigned_unit = "第1連隊"

        roster = load_json(ROSTER_FILE, dict())
        roster[str(interaction.user.id)] = {
            "discord_name": interaction.user.display_name,
            "ign": self.ign.value,
            "unit": assigned_unit,
            "rank": data.get("rank", "新兵"),
            "status": data.get("result", "合格"),
            "reason": data.get("reason", ""),
            "updated_at": datetime.now(JST).strftime("%Y-%m-%d %H:%M"),
        }
        save_json(ROSTER_FILE, roster)

        if isinstance(interaction.user, discord.Member):
            roles_to_add = list()
            if unit_role := discord.utils.get(interaction.guild.roles, name=assigned_unit):
                roles_to_add.append(unit_role)
            if recruit_role := discord.utils.get(interaction.guild.roles, name="☆Recruit（新兵）☆"):
                roles_to_add.append(recruit_role)
            if roles_to_add:
                try:
                    await interaction.user.add_roles(*roles_to_add)
                except discord.Forbidden:
                    pass

        embed = discord.Embed(
            title="🎖️ AI入隊審査・部隊配属通知",
            color=discord.Color.green() if data.get("result") == "合格" else discord.Color.orange(),
        )
        embed.add_field(name="志願者", value=f"{interaction.user.mention} ({self.ign.value})", inline=True)
        embed.add_field(name="判定", value=data.get("result", "合格"), inline=True)
        embed.add_field(name="配属部隊", value=f"**{assigned_unit}**", inline=True)
        embed.add_field(name="AI審査官講評", value=data.get("reason", "-"), inline=False)

        await interaction.channel.send(embed=embed)
        await interaction.followup.send(f"審査が完了しました！配属先：**{assigned_unit}**", ephemeral=True)


class RecruitApplyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🪖 入隊申請・AI部隊振り分けを受ける", style=discord.ButtonStyle.success, custom_id="recruit_apply_btn")
    async def apply_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RecruitModal())


class JSOCBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        self.add_view(OpRsvpView())
        self.add_view(TicketOpenView())
        self.add_view(TicketControlView())
        self.add_view(RecruitApplyView())
        await self.tree.sync()


bot = JSOCBot()


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")


@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    if before.roles == after.roles or after.bot:
        return

    role_names = {r.name for r in after.roles}
    matched_rank = None
    for full_role_name, short_rank in RANKS:
        if full_role_name in role_names:
            matched_rank = short_rank
            break

    if matched_rank:
        base_name = strip_rank_prefix(after.display_name)
        new_nick = await format_rank_nickname(matched_rank, base_name)
        if after.display_name != new_nick:
            try:
                await after.edit(nick=new_nick, reason="階級ロール連動ニックネーム自動更新")
            except discord.Forbidden:
                pass


@bot.tree.command(name="ai", description="AIに質問します")
@app_commands.describe(prompt="聞きたい内容")
async def ai_chat(interaction: discord.Interaction, prompt: str):
    if ai_client is None:
        await interaction.response.send_message("OPENAI_API_KEY が未設定です。", ephemeral=True)
        return
    await interaction.response.defer()
    res = ai_client.chat.completions.create(
        model=OPENAI_MODEL,
        messages=[
            {"role": "system", "content": "日本語で簡潔に答えてください。"},
            {"role": "user", "content": prompt},
        ],
    )
    reply = res.choices[0].message.content or "返答が空でした。"
    await interaction.followup.send(reply[:1900])


@bot.tree.command(name="vc_move", description="今のVCにいる全員を指定VCへ移動します")
@app_commands.describe(target_vc="移動先のVC")
@app_commands.checks.has_permissions(move_members=True)
async def vc_move(interaction: discord.Interaction, target_vc: discord.VoiceChannel):
    if not isinstance(interaction.user, discord.Member) or interaction.user.voice is None:
        await interaction.response.send_message("先に移動元のVCへ入ってください。", ephemeral=True)
        return
    source_vc = interaction.user.voice.channel
    moved = 0
    for member in list(source_vc.members):
        await member.move_to(target_vc)
        moved += 1
    await interaction.response.send_message(f"{moved}人を {target_vc.mention} へ移動しました。", ephemeral=True)


@bot.tree.command(name="vc_mute", description="今のVCにいるメンバーのサーバーミュートを切り替えます")
@app_commands.describe(mute="Trueでミュート、Falseで解除")
@app_commands.checks.has_permissions(mute_members=True)
async def vc_mute(interaction: discord.Interaction, mute: bool):
    if not isinstance(interaction.user, discord.Member) or interaction.user.voice is None:
        await interaction.response.send_message("先にVCへ入ってください。", ephemeral=True)
        return
    count = 0
    for member in interaction.user.voice.channel.members:
        if member.id == interaction.user.id or member.bot:
            continue
        await member.edit(mute=mute)
        count += 1
    state = "ミュート" if mute else "ミュート解除"
    await interaction.response.send_message(f"{count}人を{state}しました。", ephemeral=True)
@bot.tree.command(name="op_create", description="訓練・作戦募集パネルを作成します")
@app_commands.describe(
    title="作戦・訓練名",
    datetime_str="開催日時（例：12月21日 21:00〜）",
    limit="参加上限人数（制限なしの場合は0）",
    note="備考・集合場所など",
)
@app_commands.checks.has_permissions(manage_events=True)
async def op_create(
    interaction: discord.Interaction,
    title: str,
    datetime_str: str,
    limit: app_commands.Range[int, 0, 100] = 0,
    note: str = "時間厳守で集合してください。",
):
    op_id = datetime.now(JST).strftime("%m%d%H%M")
    op_data = {
        "op_id": op_id,
        "title": title,
        "datetime": datetime_str,
        "limit": limit,
        "note": note,
        "joined": list(),
        "late": list(),
        "absent": list(),
    }
    await interaction.response.send_message(embed=build_op_embed(op_data), view=OpRsvpView())
    sent_msg = await interaction.original_response()
    ops = load_json(OPS_FILE, dict())
    ops[str(sent_msg.id)] = op_data
    save_json(OPS_FILE, ops)


@bot.tree.command(name="ticket_setup", description="最強版チケットパネルを設置します")
@app_commands.describe(staff_role="対応スタッフのロール", log_channel="ログと履歴ファイルを送るチャンネル")
@app_commands.checks.has_permissions(administrator=True)
async def ticket_setup(interaction: discord.Interaction, staff_role: discord.Role, log_channel: discord.TextChannel):
    cfg = load_json(CONFIG_FILE, dict())
    cfg["staff_role_id"] = staff_role.id
    cfg["log_channel_id"] = log_channel.id
    save_json(CONFIG_FILE, cfg)

    embed = discord.Embed(
        title="📮 総合お問い合わせ・サポート窓口",
        description="質問・入隊相談・報告がある場合は下のボタンを押してフォームに入力してください。\n専用の非公開チャンネルが自動で作成されます。",
        color=discord.Color.blurple(),
    )
    await interaction.channel.send(embed=embed, view=TicketOpenView())
    await interaction.response.send_message("チケットパネルを設置し、スタッフロールとログ先を保存しました。", ephemeral=True)


@bot.tree.command(name="recruit_panel", description="AI自動振り分け付きの入隊申請パネルを設置します")
@app_commands.checks.has_permissions(administrator=True)
async def recruit_panel(interaction: discord.Interaction):
    embed = discord.Embed(
        title="⚔️ JSOC 入隊審査・自動部隊配属システム",
        description="下のボタンから志願書を提出すると、AIが適性を審査し最適な連隊・特殊作戦群へ自動配属します。",
        color=discord.Color.dark_green(),
    )
    await interaction.channel.send(embed=embed, view=RecruitApplyView())
    await interaction.response.send_message("入隊申請パネルを設置しました。", ephemeral=True)


@bot.tree.command(name="roster_view", description="現在の隊員名簿（部隊別）を表示します")
async def roster_view(interaction: discord.Interaction):
    roster = load_json(ROSTER_FILE, dict())
    if not roster:
        await interaction.response.send_message("現在登録されている隊員はいません。", ephemeral=True)
        return

    embed = discord.Embed(title="📋 JSOC 隊員名簿（部隊編成表）", color=discord.Color.gold())
    for unit in UNITS:
        members = [
            f"・[{v['rank']}] {v['ign']} (<@{uid}>)"
            for uid, v in roster.items()
            if v.get("unit") == unit
        ]
        embed.add_field(
            name=f"■ {unit}（{len(members)}名）",
            value="\n".join(members)[:1024] if members else "配属なし",
            inline=False,
        )
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="roster_edit", description="隊員の部隊や階級を手動で変更します")
@app_commands.describe(member="対象メンバー", unit="新しい配属部隊", rank="新しい階級")
@app_commands.choices(unit=[app_commands.Choice(name=u, value=u) for u in UNITS])
@app_commands.checks.has_permissions(manage_roles=True)
async def roster_edit(interaction: discord.Interaction, member: discord.Member, unit: str, rank: str):
    roster = load_json(ROSTER_FILE, dict())
    uid = str(member.id)
    entry = roster.get(uid, {"discord_name": member.display_name, "ign": member.display_name, "status": "合格", "reason": "手動登録"})
    entry["unit"] = unit
    entry["rank"] = rank
    entry["updated_at"] = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    roster[uid] = entry
    save_json(ROSTER_FILE, roster)
    await interaction.response.send_message(f"✅ {member.mention} を **{unit} / {rank}** に更新しました。", ephemeral=True)


@bot.tree.command(name="set_log", description="サーバーの監査ログ（削除・編集・入退出）の送信先を設定します")
@app_commands.checks.has_permissions(administrator=True)
async def set_log(interaction: discord.Interaction, channel: discord.TextChannel):
    cfg = load_json(CONFIG_FILE, dict())
    cfg["log_channel_id"] = channel.id
    save_json(CONFIG_FILE, cfg)
    await interaction.response.send_message(f"監査ログの送信先を {channel.mention} に設定しました。", ephemeral=True)


@bot.tree.command(name="ch_lock", description="現在のチャンネルの書き込みをロック／解除します")
@app_commands.describe(lock="Trueでロック、Falseで解除")
@app_commands.checks.has_permissions(manage_channels=True)
async def ch_lock(interaction: discord.Interaction, lock: bool):
    overwrite = interaction.channel.overwrites_for(interaction.guild.default_role)
    overwrite.send_messages = not lock
    await interaction.channel.set_permissions(interaction.guild.default_role, overwrite=overwrite)
    msg = "🔒 このチャンネルをロックしました。" if lock else "🔓 このチャンネルのロックを解除しました。"
    await interaction.response.send_message(msg)


@bot.tree.command(name="slowmode", description="現在のチャンネルの低速モードを設定します（0で解除）")
@app_commands.describe(seconds="待機秒数（0〜21600）")
@app_commands.checks.has_permissions(manage_channels=True)
async def slowmode(interaction: discord.Interaction, seconds: app_commands.Range[int, 0, 21600]):
    await interaction.channel.edit(slowmode_delay=seconds)
    await interaction.response.send_message(f"⏱️ 低速モードを **{seconds}秒** に設定しました。", ephemeral=True)


@bot.tree.command(name="clear", description="指定した件数のメッセージを一括削除します")
@app_commands.describe(amount="削除件数（1〜100）")
@app_commands.checks.has_permissions(manage_messages=True)
async def clear_messages(interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100]):
    await interaction.response.defer(ephemeral=True)
    deleted = await interaction.channel.purge(limit=amount)
    await interaction.followup.send(f"🗑️ {len(deleted)}件のメッセージを削除しました。", ephemeral=True)


async def send_audit_log(guild: discord.Guild, embed: discord.Embed):
    cfg = load_json(CONFIG_FILE, dict())
    log_ch_id = cfg.get("log_channel_id")
    if log_ch_id and (ch := guild.get_channel(log_ch_id)):
        await ch.send(embed=embed)


@bot.event
async def on_message_delete(message: discord.Message):
    if message.author.bot or not message.guild:
        return
    embed = discord.Embed(title="🗑️ メッセージ削除ログ", color=discord.Color.red(), timestamp=datetime.now(JST))
    embed.add_field(name="送信者", value=message.author.mention, inline=True)
    embed.add_field(name="チャンネル", value=message.channel.mention, inline=True)
    embed.add_field(name="削除された内容", value=message.content[:1000] or "（画像・埋め込みのみ）", inline=False)
    await send_audit_log(message.guild, embed)


@bot.event
async def on_message_edit(before: discord.Message, after: discord.Message):
    if before.author.bot or not before.guild or before.content == after.content:
        return
    embed = discord.Embed(title="✏️ メッセージ編集ログ", color=discord.Color.orange(), timestamp=datetime.now(JST))
    embed.add_field(name="編集者", value=before.author.mention, inline=True)
    embed.add_field(name="チャンネル", value=before.channel.mention, inline=True)
    embed.add_field(name="編集前", value=before.content[:500] or "-", inline=False)
    embed.add_field(name="編集後", value=after.content[:500] or "-", inline=False)
    await send_audit_log(before.guild, embed)


@bot.event
async def on_member_remove(member: discord.Member):
    embed = discord.Embed(
        title="🚪 メンバー退出ログ",
        description=f"{member.mention} ({member.name}) がサーバーを退出しました。",
        color=discord.Color.dark_grey(),
        timestamp=datetime.now(JST),
    )
    await send_audit_log(member.guild, embed)


if not DISCORD_TOKEN:
    raise RuntimeError("DISCORD_TOKEN が設定されていません。")

bot.run(DISCORD_TOKEN)
