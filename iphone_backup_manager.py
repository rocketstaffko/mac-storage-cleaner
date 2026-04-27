#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
iphone_backup_manager.py
iPhone / iPad バックアップ整理ツール（対話型）
==============================================
【安全方針】
- rm -rf / sudo は一切使用しません
- ゴミ箱へ移動のみ（完全削除はゴミ箱を空にするまでされません）
- 実行前に必ず対象一覧・容量を表示して確認を求めます
- 「YES_DELETE」の完全一致入力のみで実行します

【実行方法】
  python3 iphone_backup_manager.py

【前提条件（推奨）】
  pip3 install send2trash

【出力ファイル】
  ~/Desktop/iphone_backup_list.csv       バックアップ一覧
  ~/Desktop/iphone_backup_delete_log.csv 削除ログ
"""

import os
import sys
import csv
import plistlib
import datetime
import platform
import subprocess
from pathlib import Path

# ============================================================
# send2trash のインポート
# ============================================================
try:
    from send2trash import send2trash
    SEND2TRASH_AVAILABLE = True
except ImportError:
    SEND2TRASH_AVAILABLE = False

# ============================================================
# 設定
# ============================================================
HOME = Path.home()
BACKUP_DIR = HOME / "Library" / "Application Support" / "MobileSync" / "Backup"
OUTPUT_CSV  = HOME / "Desktop" / "iphone_backup_list.csv"
LOG_CSV     = HOME / "Desktop" / "iphone_backup_delete_log.csv"
CONFIRM_KEYWORD = "YES_DELETE"

# ============================================================
# ユーティリティ
# ============================================================

def get_dir_size_mb(path: Path) -> float:
    """ディレクトリの合計サイズをMBで返す"""
    total = 0
    try:
        for dirpath, _, filenames in os.walk(str(path)):
            for fname in filenames:
                fp = Path(dirpath) / fname
                try:
                    total += fp.stat().st_size
                except Exception:
                    pass
    except Exception:
        pass
    return total / (1024 * 1024)

def read_info_plist(backup_path: Path) -> dict:
    """バックアップフォルダ内の Info.plist を読み込む"""
    plist_path = backup_path / "Info.plist"
    if not plist_path.exists():
        return {}
    try:
        with open(plist_path, "rb") as f:
            return plistlib.load(f)
    except Exception:
        return {}

def read_manifest_plist(backup_path: Path) -> dict:
    """Manifest.plist を読み込む（暗号化・iOS バージョン確認）"""
    plist_path = backup_path / "Manifest.plist"
    if not plist_path.exists():
        return {}
    try:
        with open(plist_path, "rb") as f:
            return plistlib.load(f)
    except Exception:
        return {}

def format_date(dt) -> str:
    if isinstance(dt, datetime.datetime):
        return dt.strftime("%Y-%m-%d %H:%M")
    return str(dt) if dt else "不明"

def format_mb(mb: float) -> str:
    if mb >= 1024:
        return f"{mb/1024:.2f} GB"
    return f"{mb:.0f} MB"

def days_since(dt) -> int:
    if isinstance(dt, datetime.datetime):
        delta = datetime.datetime.now() - dt.replace(tzinfo=None)
        return delta.days
    return 0

def move_to_trash_applescript(path: str) -> bool:
    posix_path = path.replace('"', '\\"')
    script = f'''
    tell application "Finder"
        move (POSIX file "{posix_path}") to trash
    end tell
    '''
    result = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True, text=True, timeout=60
    )
    return result.returncode == 0

def safe_move_to_trash(path: str) -> tuple[bool, str]:
    """ゴミ箱へ安全に移動"""
    p = Path(path)
    if not p.exists():
        return False, "パスが存在しません"

    if SEND2TRASH_AVAILABLE:
        try:
            send2trash(path)
            return True, ""
        except Exception:
            pass

    try:
        ok = move_to_trash_applescript(path)
        return (True, "") if ok else (False, "AppleScript移動失敗")
    except Exception as e:
        return False, str(e)

# ============================================================
# バックアップ情報の収集
# ============================================================

def collect_backups() -> list[dict]:
    """全バックアップの情報を収集する"""
    if not BACKUP_DIR.exists():
        return []

    # PermissionError を事前にチェック
    try:
        entries = sorted(BACKUP_DIR.iterdir())
    except PermissionError:
        print()
        print("=" * 70)
        print("  ❌ アクセス権限エラー（PermissionError）")
        print("=" * 70)
        print()
        print("  Terminal に「フルディスクアクセス」が付与されていないため、")
        print("  バックアップフォルダを読み取れません。")
        print()
        print("  ▶ 解決方法（所要時間：約1分）")
        print()
        print("  1. Apple メニュー（左上）→「システム設定」を開く")
        print("  2. 左メニューの「プライバシーとセキュリティ」をクリック")
        print("  3. 右側の「フルディスクアクセス」をクリック")
        print("  4. 画面右下の「＋」ボタンをクリック")
        print("  5. /Applications/Utilities/Terminal.app を選択して追加")
        print("     （Homebrew版の場合は /opt/homebrew/... のターミナルも追加）")
        print("  6. ターミナルを完全に終了して再起動")
        print("  7. python3 ~/iphone_backup_manager.py を再実行")
        print()
        print("  ※ または以下のコマンドで設定画面を直接開けます：")
        print('     open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"')
        print()
        print("=" * 70)
        sys.exit(1)

    backups = []
    for entry in entries:
        if not entry.is_dir():
            continue

        info     = read_info_plist(entry)
        manifest = read_manifest_plist(entry)

        # デバイス情報
        device_name   = info.get("Device Name",   info.get("Display Name", "不明"))
        product_name  = info.get("Product Name",  "不明")
        product_type  = info.get("Product Type",  "")
        serial        = info.get("Serial Number", "")
        ios_version   = info.get("Product Version",
                                 manifest.get("Lockdown", {}).get("ProductVersion", "不明"))
        build_version = info.get("Build Version", "")
        last_backup   = info.get("Last Backup Date")
        encrypted     = manifest.get("IsEncrypted", False)

        # サイズ計算
        size_mb = get_dir_size_mb(entry)
        age_days = days_since(last_backup)

        # 推奨アクション
        if age_days > 365:
            recommendation = "⚠️  1年以上前 → 削除候補"
            priority = "高"
        elif age_days > 180:
            recommendation = "🔶 半年以上前 → 要確認"
            priority = "中"
        elif age_days > 90:
            recommendation = "🔷 3ヶ月以上前 → 保持推奨"
            priority = "低"
        else:
            recommendation = "✅ 直近バックアップ → 保持推奨"
            priority = "保持"

        backups.append({
            "uuid":           entry.name,
            "path":           str(entry),
            "device_name":    device_name,
            "product_name":   product_name,
            "product_type":   product_type,
            "serial":         serial,
            "ios_version":    ios_version,
            "build_version":  build_version,
            "last_backup":    last_backup,
            "last_backup_str":format_date(last_backup),
            "encrypted":      "あり" if encrypted else "なし",
            "size_mb":        round(size_mb, 1),
            "age_days":       age_days,
            "recommendation": recommendation,
            "priority":       priority,
        })

    # 日付の新しい順（最新が上）
    backups.sort(key=lambda x: x.get("last_backup") or datetime.datetime.min, reverse=True)
    return backups

# ============================================================
# 表示
# ============================================================

def print_header():
    print()
    print("=" * 70)
    print("  📱 iPhone / iPad バックアップ整理ツール")
    print("     ※ ゴミ箱へ移動のみ（完全削除はしません）")
    print("=" * 70)

def print_backup_table(backups: list[dict]):
    if not backups:
        print("\n  バックアップが見つかりませんでした。")
        print(f"  確認パス: {BACKUP_DIR}")
        return

    total_mb = sum(b["size_mb"] for b in backups)
    print(f"\n  バックアップ保存場所: {BACKUP_DIR}")
    print(f"  合計: {len(backups)} 件 / {format_mb(total_mb)}\n")

    # テーブルヘッダー
    print(f"  {'No':>3}  {'デバイス名':<20} {'機種':<14} {'iOS':<8} {'容量':>8} {'最終バックアップ':<18} {'経過':<8} {'推奨'}")
    print("  " + "─" * 96)

    for i, b in enumerate(backups, 1):
        age_str = f"{b['age_days']}日前" if b['age_days'] > 0 else "本日"
        name    = b["device_name"][:19]
        product = b["product_name"][:13]
        ios     = b["ios_version"][:7]
        size    = format_mb(b["size_mb"])
        date    = b["last_backup_str"][:17]
        rec     = b["recommendation"]

        # 1年以上は赤字（ANSIカラー）
        if b["priority"] == "高":
            line = f"\033[91m  {i:>3}  {name:<20} {product:<14} {ios:<8} {size:>8} {date:<18} {age_str:<8} {rec}\033[0m"
        elif b["priority"] == "中":
            line = f"\033[93m  {i:>3}  {name:<20} {product:<14} {ios:<8} {size:>8} {date:<18} {age_str:<8} {rec}\033[0m"
        else:
            line = f"  {i:>3}  {name:<20} {product:<14} {ios:<8} {size:>8} {date:<18} {age_str:<8} {rec}"
        print(line)

    print("  " + "─" * 96)
    print(f"  合計容量: {format_mb(total_mb)}")
    print()
    print("  🔴 赤 = 1年以上前（削除候補）  🟡 黄 = 半年以上前（要確認）")
    print()

# ============================================================
# ユーザー選択
# ============================================================

def parse_selection(input_str: str, max_count: int) -> list[int]:
    """
    入力例:
      "1"       → [1]
      "1,3,5"   → [1, 3, 5]
      "1-3"     → [1, 2, 3]
      "1,3-5,7" → [1, 3, 4, 5, 7]
    """
    selected = set()
    parts = input_str.replace(" ", "").split(",")
    for part in parts:
        if "-" in part:
            try:
                start, end = part.split("-", 1)
                for n in range(int(start), int(end) + 1):
                    if 1 <= n <= max_count:
                        selected.add(n)
            except ValueError:
                pass
        else:
            try:
                n = int(part)
                if 1 <= n <= max_count:
                    selected.add(n)
            except ValueError:
                pass
    return sorted(selected)

def prompt_selection(backups: list[dict]) -> list[dict]:
    """バックアップ選択UIを表示"""
    print("  ─── 削除したいバックアップを選択 ─────────────────────────────")
    print("  番号を入力してください（複数可）")
    print("  例: 1          → No.1のみ")
    print("  例: 1,3,5      → No.1, 3, 5")
    print("  例: 2-4        → No.2, 3, 4")
    print("  例: 1,3-5,7    → No.1, 3, 4, 5, 7")
    print("  何も入力せずEnter → キャンセル")
    print()

    raw = input("  選択 > ").strip()
    if not raw:
        return []

    indices = parse_selection(raw, len(backups))
    if not indices:
        print("\n  ⚠️  有効な番号がありませんでした。")
        return []

    selected = [backups[i - 1] for i in indices]
    return selected

# ============================================================
# 確認表示
# ============================================================

def print_confirm(selected: list[dict]):
    total_mb = sum(b["size_mb"] for b in selected)
    print()
    print("=" * 70)
    print("  🗑️  以下のバックアップをゴミ箱へ移動します")
    print("=" * 70)
    for b in selected:
        print(f"  ✦ {b['device_name']} / {b['product_name']} / iOS {b['ios_version']}")
        print(f"    最終バックアップ: {b['last_backup_str']} （{b['age_days']}日前）")
        print(f"    サイズ: {format_mb(b['size_mb'])}  暗号化: {b['encrypted']}")
        print(f"    パス:   {b['path']}")
        print()
    print(f"  合計: {len(selected)} 件 / {format_mb(total_mb)}")
    print()
    print("  ⚠️  ゴミ箱へ移動します（完全削除ではありません）")
    print("       Finder → ゴミ箱 から復元可能です")
    print("=" * 70)

# ============================================================
# CSV出力
# ============================================================

def write_backup_csv(backups: list[dict]):
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "No", "デバイス名", "機種", "iOSバージョン",
        "容量_MB", "容量_表示", "最終バックアップ", "経過日数",
        "暗号化", "推奨", "UUID", "パス"
    ]
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for i, b in enumerate(backups, 1):
            writer.writerow({
                "No":           i,
                "デバイス名":   b["device_name"],
                "機種":         b["product_name"],
                "iOSバージョン":b["ios_version"],
                "容量_MB":      b["size_mb"],
                "容量_表示":    format_mb(b["size_mb"]),
                "最終バックアップ": b["last_backup_str"],
                "経過日数":     b["age_days"],
                "暗号化":       b["encrypted"],
                "推奨":         b["recommendation"],
                "UUID":         b["uuid"],
                "パス":         b["path"],
            })
    print(f"  📄 一覧CSVを出力しました: {OUTPUT_CSV}")

def write_log_csv(log_rows: list[dict]):
    LOG_CSV.parent.mkdir(parents=True, exist_ok=True)
    columns = ["No", "デバイス名", "パス", "容量_MB", "実行結果", "エラー内容", "実行日時"]
    with open(LOG_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in log_rows:
            writer.writerow({col: row.get(col, "") for col in columns})
    print(f"  📄 削除ログを出力しました: {LOG_CSV}")

# ============================================================
# ゴミ箱移動実行
# ============================================================

def execute_delete(selected: list[dict]):
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_rows = []
    success_count = 0
    success_mb = 0.0

    print()
    print("  ゴミ箱へ移動中...")
    print()

    for i, b in enumerate(selected, 1):
        path = b["path"]
        name = b["device_name"]
        print(f"  [{i}/{len(selected)}] {name} ({format_mb(b['size_mb'])}) ...", end=" ", flush=True)

        ok, err = safe_move_to_trash(path)

        if ok:
            print("✅ 完了")
            success_count += 1
            success_mb += b["size_mb"]
            result = "成功（ゴミ箱へ移動）"
        else:
            print(f"❌ 失敗: {err}")
            result = "失敗"

        log_rows.append({
            "No":        i,
            "デバイス名": name,
            "パス":      path,
            "容量_MB":   b["size_mb"],
            "実行結果":  result,
            "エラー内容": err,
            "実行日時":  now_str,
        })

    # ログCSV書き出し
    write_log_csv(log_rows)

    # 完了サマリー
    print()
    print("=" * 70)
    print("  📊 実行結果")
    print("=" * 70)
    print(f"  成功: {success_count} 件  /  {format_mb(success_mb)} をゴミ箱へ移動")
    failed = len(selected) - success_count
    if failed > 0:
        print(f"  失敗: {failed} 件  （ログCSVを確認してください）")
    print()
    if success_mb > 0:
        print(f"  💡 Finder → ゴミ箱を空にする  で {format_mb(success_mb)} が解放されます")
    print("=" * 70)

# ============================================================
# メインフロー
# ============================================================

def main():
    print_header()

    if platform.system() != "Darwin":
        print("❌ このスクリプトはmacOS専用です。")
        sys.exit(1)

    if not SEND2TRASH_AVAILABLE:
        print("\n  ⚠️  send2trash が未インストールです。AppleScript経由でゴミ箱移動します。")
        print("     （推奨）: pip3 install send2trash\n")

    # バックアップ情報収集
    print("\n  🔍 バックアップを検索中...")
    backups = collect_backups()

    if not backups:
        print(f"\n  バックアップが見つかりませんでした。")
        print(f"  確認パス: {BACKUP_DIR}")
        print(f"\n  Finder でバックアップが存在するか確認してください:")
        print(f"  移動先: ~/Library/Application Support/MobileSync/Backup/")
        sys.exit(0)

    # 一覧表示
    print_backup_table(backups)

    # CSV出力
    write_backup_csv(backups)

    # メインループ
    while True:
        print()
        print("  操作を選んでください:")
        print("  [1] 削除するバックアップを選択する")
        print("  [2] 一覧を再表示する")
        print("  [3] 終了する")
        print()
        choice = input("  選択 > ").strip()

        if choice == "1":
            selected = prompt_selection(backups)
            if not selected:
                print("\n  キャンセルしました。")
                continue

            # 確認表示
            print_confirm(selected)

            # 最終確認入力
            print(f"  実行するには「{CONFIRM_KEYWORD}」と入力してください。")
            print(f"  それ以外の入力でキャンセルします。")
            print()
            user_input = input("  入力 > ").strip()

            if user_input == CONFIRM_KEYWORD:
                execute_delete(selected)
                # 削除後は一覧を更新
                print("\n  一覧を更新中...")
                backups = collect_backups()
                if backups:
                    print_backup_table(backups)
                else:
                    print("\n  残りのバックアップはありません。")
                    break
            else:
                print(f"\n  ✅ キャンセルしました。（入力値: '{user_input}'）")

        elif choice == "2":
            backups = collect_backups()
            print_backup_table(backups)

        elif choice == "3" or choice.lower() in {"q", "exit", "quit"}:
            print("\n  終了します。\n")
            break

        else:
            print("  1, 2, 3 のいずれかを入力してください。")

if __name__ == "__main__":
    main()
