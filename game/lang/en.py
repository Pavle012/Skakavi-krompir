"""English strings."""

STRINGS = {
    # common
    "common.back": "Back", "common.cancel": "Cancel", "common.close": "Close", "common.ok": "OK",
    "common.on": "ON", "common.off": "OFF",
    "input.hint": "Enter to confirm  •  Escape to cancel",

    # main menu
    "menu.start": "Start Game", "menu.daily": "Daily Challenge", "menu.multiplayer": "Multiplayer",
    "menu.achievements": "Achievements", "menu.settings": "Settings", "menu.scores": "Scores",
    "menu.replays": "Replays", "menu.quit": "Quit",

    # modes / difficulty / effects
    "mode.Classic": "Classic", "mode.Time Attack": "Time Attack",
    "difficulty.Easy": "Easy", "difficulty.Normal": "Normal", "difficulty.Hard": "Hard",
    "effect.shield_name": "Shield", "effect.boost": "Speed boost", "effect.slow": "Slow motion",
    "effect.shield": "SHIELD!", "effect.speed_up": "SPEED UP!", "effect.slow_mo": "SLOW MO!",

    # HUD
    "hud.points": "Points: {points}", "hud.time": "Time: {seconds}s",
    "hud.best": "Best: {pb}", "hud.wr": "World record: {wr}",
    "hud.hint_jump": "Press {key} or click to jump",
    "ghost.label": "GHOST",

    # pause / lose
    "pause.title": "PAUSED", "pause.resume": "Resume",
    "pause.update": "Update", "pause.main_menu": "Main menu",
    "lose.title": "YOU LOST!", "lose.score": "Final Score: {points}", "lose.restart": "Restart",
    "lose.leaderboard": "Leaderboard", "lose.save_replay": "Save Replay", "lose.saved": "Replay saved!",
    "lose.ready": "Ready Up", "lose.stop_server": "Stop Server",
    "lose.submitting": "Submitting score...",
    "lose.rank": "Leaderboard rank: #{rank}", "lose.rank_wr": "You hold the world record!",
    "lose.achievement": "Achievement: {title}",
    "record.pb": "NEW PERSONAL BEST!", "record.wr": "NEW WORLD RECORD!", "record.score": "{points} points",

    # replays
    "replay.status": "REPLAY: {status} ({speed}x)", "replay.paused": "PAUSED", "replay.playing": "PLAYING",
    "replay.help": "P: Pause | +/-: Speed | R: Restart | Esc: Menu",
    "replay.finished": "Replay finished", "replay.again": "Watch again",
    "replays.title": "Saved Replays", "replays.col_time": "Time", "replays.watch": "Watch",
    "replays.race": "Race", "replays.copy": "Copy", "replays.none": "No replays saved yet.",
    "replays.skipped": "{count} older replay(s) are not compatible with version 3.",

    # scores
    "scores.local_title": "Your Scores", "scores.public_title": "Leaderboard",
    "scores.col_score": "Score", "scores.col_name": "Name", "scores.col_category": "Category",
    "scores.col_date": "Date", "scores.col_rank": "Rank", "scores.col_player": "Player",
    "scores.top": "Top: {score} by {name} ({date})",
    "scores.none": "No scores yet.", "scores.none_hint": "Play a game to get on the board!",
    "scores.public": "Online", "scores.next_category": "Next category",
    "scores.fetch_failed": "Could not reach the server.", "scores.empty": "No verified scores yet.",
    "scores.daily_label": "Daily challenge {day}",

    # achievements
    "ach.col_achievement": "Achievement", "ach.col_description": "Description", "ach.col_progress": "Progress",
    "ach.count": "Unlocked: {unlocked}/{total}", "ach.unlocked": "Unlocked!",
    "ach.first_steps.title": "First Steps", "ach.first_steps.desc": "Score 10 points",
    "ach.master.title": "Potato Master", "ach.master.desc": "Score 50 points",
    "ach.legend.title": "Potato Legend", "ach.legend.desc": "Score 100 points",
    "ach.collector.title": "Powerup Collector", "ach.collector.desc": "Collect 50 powerups",
    "ach.survivor.title": "Survivor", "ach.survivor.desc": "Collect 5 powerups in one run",
    "ach.persistent.title": "Persistent", "ach.persistent.desc": "Play 100 games",

    # settings
    "settings.title": "Settings",
    "settings.sec_gameplay": "Gameplay",
    "settings.sec_display": "Display & Performance", "settings.sec_controls": "Controls",
    "settings.sec_audio": "Audio & Online", "settings.sec_assets": "Custom Assets", "settings.sec_danger": "Danger Zone",
    "settings.difficulty": "Difficulty", "settings.game_mode": "Game Mode",

    "settings.max_fps": "Max FPS", "settings.ui_scale": "Render scale", "settings.scale_fit": "Fit window", "settings.fullscreen": "Fullscreen",
    "settings.auto_pause": "Pause when window loses focus", "settings.language": "Language",
    "settings.key_jump": "Jump key", "settings.key_pause": "Pause key", "settings.press_key": "Press a key...",
    "settings.volume": "Volume", "settings.muted": "Muted", "settings.discord": "Discord Rich Presence (restart)",
    "settings.browse": "Browse...", "settings.upload_font": "Upload Font", "settings.upload_potato": "Upload Potato Image",
    "settings.upload_jump": "Upload Jump Sound", "settings.upload_death": "Upload Death Sound",
    "settings.upload_score": "Upload Score Sound", "settings.upload_powerup": "Upload Powerup Sound",
    "settings.upload_music": "Upload Music", "settings.reset": "Reset Settings", "settings.reset_btn": "Reset",
    "settings.pick_font": "Select a Font File", "settings.pick_potato": "Select Potato Image (PNG)",
    "settings.pick_sound": "Select Sound File", "settings.font_files": "Font files",
    "settings.png_files": "Transparent PNG", "settings.audio_files": "Audio files",

    # name screen / accounts
    "name.title": "Enter Your Name", "name.label": "Your name:", "name.password": "Password:",
    "name.online": "Online account (sign in / sign up)", "name.remember": "Remember me",
    "name.save": "Save", "name.exit": "Exit", "name.hint": "Enter to save  •  Esc to exit",
    "name.confirm_create": "No such account. Press Enter again to create it.",
    "name.err_need_password": "Password required", "name.err_password": "Wrong password",
    "name.err_rate": "Too many attempts, try later", "name.err_exists": "That name is already taken",
    "name.err_invalid": "Invalid name or password", "name.err_server": "Could not reach the server",
    "account.title": "Online account", "account.needed": "Friends and chat need an online account.",
    "account.create_q": "No account called '{name}'. Create it?", "account.create": "Create account",
    "account.failed": "Sign-in failed.",

    # multiplayer / friends / chat
    "mp.title": "Multiplayer", "mp.subtitle": "Host a game or join one!", "mp.host": "Host Game",
    "mp.join_code": "Join with Code", "mp.code_prompt": "Paste the lobby code:", "mp.chat": "Chat",
    "mp.friends": "Friends", "mp.connect_failed": "Could not connect to that lobby.",
    "mp.host_failed": "Could not create a lobby.",
    "lobby.title": "Lobby", "lobby.players": "Players connected: {count}", "lobby.you": "(You)",
    "lobby.start": "Start Game", "lobby.disconnect": "Disconnect",
    "friends.title": "Friends", "friends.subtitle": "Manage friends and find their games.",
    "friends.view": "View Friends", "friends.inbox": "Inbox", "friends.hosts": "Friends' Games",
    "friends.add": "Add Friend", "friends.none": "You have no friends yet.",
    "friends.add_prompt": "Friend's username:", "friends.request_title": "Friend Request",
    "friends.sent": "Friend request sent to {name}.", "friends.send_failed": "Could not send the request.",
    "friends.no_pending": "No pending friend requests.", "friends.accept": "Accept", "friends.reject": "Reject",
    "friends.accepted": "Accepted {name}.", "friends.rejected": "Rejected {name}.",
    "friends.action_failed": "That did not work.", "friends.hosts_title": "Friends' Games",
    "friends.no_hosts": "None of your friends are hosting.", "friends.connect": "Join",
    "friends.col_friend": "Friend", "friends.col_requester": "From", "friends.col_message": "Message",
    "friends.col_host": "Game", "friends.col_owner": "Owner", "friends.col_desc": "Description",
    "chat.title": "Chat", "chat.send": "Send", "chat.you": "You",
    "chat.need_friends": "You need friends before you can chat.",

    # Discord presence
    "presence.menu": "In the menus", "presence.ready": "Ready to play", "presence.playing": "Playing {mode}",
    "presence.paused": "Paused", "presence.over": "Game over", "presence.replay": "Watching a replay",
    "presence.mp": "In multiplayer", "presence.browsing": "Browsing available games",
    "presence.mp_play": "Playing multiplayer", "presence.lobby": "In a multiplayer lobby",
    "presence.players": "{count} players",
    "lose.err_offline": "Score not submitted: server unreachable",
    "lose.err_version": "Score rejected: the server runs a different game version",
    "lose.err_auth": "Score rejected: sign in to post under this name",
    "lose.err_rate": "Score not submitted: too many submissions",
    "lose.err_rejected": "Score rejected by the server",
    "lose.score_mismatch": "Server counted {server} points (you had {local})",
    "menu.server_mismatch": "Online scores are off: the server runs a different game version",
}
