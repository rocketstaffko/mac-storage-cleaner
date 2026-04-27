#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mac_trash_mover.py
CSV確認後のゴミ箱移動スクリプト
================================
【安全方針】
- rm -rf は一切使用しません
- sudo は一切使用しません
- 完全削除は行いません（ゴミ箱へ移動のみ）
- 「削除リスク：低」かつ「自動削除対象：TRUE」のファイルのみ対象
- 実行前に対象ファイル一覧と合計容量を表示し、確認を求めます
- 確認入力は「YES_MOVE_TO_TRASH」の完全一致のみ有効

【前提条件】
  pip3 install send2trash

【実行方法】
  python3 mac_trash_mover.py
  （または: python3 mac_trash_mover.py --csv /path/to/custom.csv）

【出力ファイル】
  ~/Desktop/storage_cleanup_result_log.csv
"""

import os
import sys
import csv
import datetime
import platform
import argparse
from pathlib import Path

# send2trash のインポート
try:
    from send2trash import send2trash
    SEND2TRASH_AVAILABLE = True
except ImportError:
    SEND2TRASH_AVAILABLE = False

# ============================================================
# 設定
# ============================================================

HOME = Path.home()
DEFAULT_INPUT_CSV = HOME / "Desktop" / "storage_cleanup_candidates.csv"
DEFAULT_LOG_CSV = HOME / "Desktop" / "storage_cleanup_result_log.csv"

# 実行確認キーワード（完全一致）
CONFIRM_KEYWORD = "YES_MOVE_TO_TRASH"

# ============================================================
# send2trash のフォールバック（AppleScript経由）
# ============================================================

def move_to_trash_applescript(file_path: str) -> bool:
    """
    send2trash が使えない場合のフォールバック。
    AppleScriptでMac標準のゴミ箱へ移動する。
    """
    import subprocess
    posix_path = file_path.replace('"', '\\"')
    script = f'''
    tell application "Finder"
        move (POSIX file "{posix_path}") to trash
    end tell
    '''
    result = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True,
        timeout=30
    )
    return result.returncode == 0

def safe_move_to_trash(file_path: str) -> tuple[bool, str]:
    """
    ファイルをゴミ箱へ安全に移動する。
    send2trash が利用可能ならそちらを使い、
    なければ AppleScript にフォールバック。
    戻り値: (成功したか, エラーメッセージ)
    """
    p = Path(file_path)
    if not p.exists():
        return False, "ファイルが存在しません"

    if SEND2TRASH_AVAILABLE:
        try:
            send2trash(file_path)
            return True, ""
        except Exception as e:
            # send2trash 失敗時は AppleScript にフォールバック
            pass

    # AppleScript フォールバック
    try:
        success = move_to_trash_applescript(file_path)
        if success:
            return True, ""
        else:
            return False, "AppleScript経由のゴミ箱移動に失敗しました"
    except Exception as e:
        return False, str(e)

# ============================================================
# CSV読み込み
# ============================================================

def load_candidates(csv_path: Path) -> list[dict]:
    """CSVから削除候補を読み込む"""
    rows = []
    try:
        with open(csv_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(row)
    except FileNotFoundError:
        print(f"❌ CSVファイルが見つかりません: {csv_path}")
        print(f"   まず mac_storage_scan.py を実行して調査CSVを作成してください。")
        sys.exit(1)
    except Exception as e:
        print(f"❌ CSV読み込みエラー: {e}")
        sys.exit(1)
    return rows

def filter_auto_delete_targets(rows: list[dict]) -> list[dict]:
    """
    自動削除対象（低リスク・自動削除対象=TRUE）のみ抽出。
    フォルダ（拡張子が「（フォルダ）」）はゴミ箱移動対象から除外する。
    """
    targets = []
    for row in rows:
        risk = row.get("削除リスク", "").strip()
        auto = row.get("自動削除対象", "").strip().upper()
        ext = row.get("拡張子", "").strip()
        if risk == "低" and auto == "TRUE" and ext != "（フォルダ）":
            targets.append(row)
    return targets

# ============================================================
# 実行前の確認表示
# ============================================================

def print_preview(targets: list[dict]):
    """実行前に対象ファイルの一覧と合計容量を表示"""
    total_mb = sum(float(r.get("容量_MB", 0) or 0) for r in targets)
    total_gb = round(total_mb / 1024, 3)

    print("\n" + "="*60)
    print("📋 ゴミ箱移動 対象ファイル一覧")
    print("="*60)
    print(f"  対象ファイル数: {len(targets):,} 件")
    print(f"  合計容量:       {total_mb:,.1f} MB  ({total_gb} GB)")
    print(f"  移動先:         ゴミ箱（削除ではありません）")
    print()

    for i, row in enumerate(targets, 1):
        size_mb = float(row.get("容量_MB", 0) or 0)
        print(f"  [{i:4d}] {size_mb:8.1f} MB  {row.get('ファイルパス', '')}")
        if i >= 50 and len(targets) > 50:
            print(f"  ...他 {len(targets) - 50} 件（CSVを参照してください）")
            break

    print()
    print("="*60)
    print("⚠️  【注意事項】")
    print("  - ファイルはゴミ箱へ移動されます（完全削除ではありません）")
    print("  - ゴミ箱から復元することができます")
    print("  - rm -rf / sudo は一切使用しません")
    print("  - ゴミ箱へ移動後に「ゴミ箱を空にする」で初めて削除されます")
    print("="*60)

# ============================================================
# ユーザー確認
# ============================================================

def confirm_execution(targets: list[dict]) -> bool:
    """ユーザーに実行確認を求める"""
    print()
    print(f"  ✏️  実行するには以下を正確に入力してください:")
    print(f"  → {CONFIRM_KEYWORD}")
    print()
    user_input = input("  入力: ").strip()

    if user_input == CONFIRM_KEYWORD:
        return True
    else:
        print()
        print(f"  ✅ 処理を中止しました。（入力値: '{user_input}'）")
        print(f"     ゴミ箱移動を実行する場合は「{CONFIRM_KEYWORD}」と入力してください。")
        return False

# ============================================================
# ゴミ箱移動実行
# ============================================================

LOG_COLUMNS = [
    "ID", "ファイルパス", "容量_MB", "実行結果", "エラー内容", "実行日時"
]

def execute_trash_move(targets: list[dict], log_path: Path):
    """ゴミ箱移動を実行し、結果をログCSVに記録する"""
    print()
    print("="*60)
    print("🗑️  ゴミ箱移動 実行中...")
    print("="*60)

    log_rows = []
    success_count = 0
    error_count = 0
    success_mb = 0.0
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for i, row in enumerate(targets, 1):
        file_path = row.get("ファイルパス", "").strip()
        size_mb = float(row.get("容量_MB", 0) or 0)

        if not file_path:
            log_rows.append({
                "ID": i,
                "ファイルパス": file_path,
                "容量_MB": size_mb,
                "実行結果": "スキップ",
                "エラー内容": "ファイルパスが空",
                "実行日時": now_str,
            })
            continue

        print(f"  [{i:4d}/{len(targets)}] {Path(file_path).name[:60]}", end=" ... ", flush=True)

        success, error_msg = safe_move_to_trash(file_path)

        if success:
            print("✅ 完了")
            success_count += 1
            success_mb += size_mb
            log_rows.append({
                "ID": i,
                "ファイルパス": file_path,
                "容量_MB": size_mb,
                "実行結果": "成功（ゴミ箱へ移動）",
                "エラー内容": "",
                "実行日時": now_str,
            })
        else:
            print(f"❌ 失敗: {error_msg}")
            error_count += 1
            log_rows.append({
                "ID": i,
                "ファイルパス": file_path,
                "容量_MB": size_mb,
                "実行結果": "失敗",
                "エラー内容": error_msg,
                "実行日時": now_str,
            })

    # ログCSV書き出し
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=LOG_COLUMNS)
        writer.writeheader()
        for row in log_rows:
            writer.writerow({col: row.get(col, "") for col in LOG_COLUMNS})

    # 完了サマリー
    print()
    print("="*60)
    print("📊 実行結果サマリー")
    print("="*60)
    print(f"  成功:   {success_count:,} 件  ({success_mb:.1f} MB → ゴミ箱へ移動済み)")
    print(f"  失敗:   {error_count:,} 件")
    print(f"  合計:   {len(targets):,} 件")
    print()
    print(f"  📄 実行ログ: {log_path}")
    print()
    if success_mb > 0:
        print(f"  💡 次に「Finder → ゴミ箱を空にする」を実行すると")
        print(f"     約 {success_mb:.0f} MB ({round(success_mb/1024, 2)} GB) が解放されます")
    print("="*60)

# ============================================================
# send2trash インストール確認・ガイド
# ============================================================

def check_send2trash():
    """send2trash の利用可能確認"""
    if not SEND2TRASH_AVAILABLE:
        print()
        print("⚠️  send2trash が見つかりません。AppleScript経由でゴミ箱移動します。")
        print("   （より安全な動作のため、以下でインストールをお勧めします）")
        print("   pip3 install send2trash")
        print()

# ============================================================
# メイン
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="Mac ストレージ整理 - CSV確認後のゴミ箱移動スクリプト"
    )
    parser.add_argument(
        "--csv",
        type=str,
        default=str(DEFAULT_INPUT_CSV),
        help=f"対象CSVファイルパス（デフォルト: {DEFAULT_INPUT_CSV}）",
    )
    parser.add_argument(
        "--log",
        type=str,
        default=str(DEFAULT_LOG_CSV),
        help=f"実行ログCSVファイルパス（デフォルト: {DEFAULT_LOG_CSV}）",
    )
    args = parser.parse_args()

    print("="*60)
    print("🗑️  Mac ストレージ整理 - ゴミ箱移動スクリプト")
    print("   ※ 低リスク・自動削除対象=TRUEのファイルのみ対象")
    print("   ※ rm -rf / sudo は一切使用しません")
    print("="*60)

    if platform.system() != "Darwin":
        print("❌ このスクリプトはmacOS専用です。")
        sys.exit(1)

    check_send2trash()

    csv_path = Path(args.csv)
    log_path = Path(args.log)

    print(f"\n📂 入力CSV: {csv_path}")
    print(f"📝 ログCSV: {log_path}")

    # CSV読み込み
    all_rows = load_candidates(csv_path)
    print(f"\n  → 全候補: {len(all_rows):,} 件読み込みました")

    # フィルタリング
    targets = filter_auto_delete_targets(all_rows)

    if not targets:
        print()
        print("✅ ゴミ箱移動対象のファイルが見つかりませんでした。")
        print("   CSVの「削除リスク=低」かつ「自動削除対象=TRUE」のファイルが対象です。")
        print("   CSVを確認し、必要に応じて「自動削除対象」をTRUEに更新してください。")
        sys.exit(0)

    # プレビュー表示
    print_preview(targets)

    # ユーザー確認
    if not confirm_execution(targets):
        sys.exit(0)

    # ゴミ箱移動実行
    execute_trash_move(targets, log_path)

if __name__ == "__main__":
    main()
