#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mac_storage_scan.py
Mac ストレージ調査・削除候補CSV出力スクリプト
========================================
【安全方針】
- このスクリプトは調査・CSV出力のみを行います
- ファイルの削除・移動は一切行いません
- 権限エラーはスキップしてログに残します
- ドライラン専用スクリプトです

【実行方法】
  python3 mac_storage_scan.py

【出力ファイル】
  ~/Desktop/storage_cleanup_candidates.csv
"""

import os
import sys
import csv
import hashlib
import datetime
import platform
import subprocess
import shutil
from pathlib import Path
from collections import defaultdict

# ============================================================
# 設定パラメータ（必要に応じて変更してください）
# ============================================================

HOME = Path.home()
OUTPUT_CSV = HOME / "Desktop" / "storage_cleanup_candidates.csv"

# スキャン対象のルートディレクトリ（ホーム配下）
SCAN_ROOTS = [
    HOME / "Downloads",
    HOME / "Desktop",
    HOME / "Movies",
    HOME / "Documents",
    HOME / "Pictures",
    HOME / "Music",
    HOME / "Public",
    HOME / "Sites",
    HOME / "Developer",
    HOME / "opt",
    HOME / "go",
    HOME / "projects",
    HOME / "workspace",
    HOME / "repos",
    HOME / "src",
    HOME / "code",
]

# 存在するものだけを対象にする
SCAN_ROOTS = [p for p in SCAN_ROOTS if p.exists()]

# ゴミ箱
TRASH_PATH = HOME / ".Trash"

# ============================================================
# 除外設定（絶対に触らないパス）
# ============================================================

EXCLUDED_PATHS = [
    "/System",
    "/Library",
    "/Applications",
    "/private",
    "/usr",
    "/bin",
    "/sbin",
    "/etc",
    "/var",
    str(HOME / "Library"),
    str(HOME / "iCloud Drive"),
    str(HOME / "Google Drive"),
    str(HOME / "Dropbox"),
    str(HOME / "OneDrive"),
    str(HOME / "Box"),
    str(HOME / "Pictures" / "Photos Library.photoslibrary"),
    str(HOME / "Music" / "iTunes"),
    str(HOME / "Music" / "Music"),
]

# クラウド同期フォルダのパターン
CLOUD_PATTERNS = [
    "iCloud",
    "Google Drive",
    "Dropbox",
    "OneDrive",
    "Box Sync",
    "Box Drive",
    "pCloud",
    "Sync",
]

# 機密・業務ファイル名キーワード（含む場合は高リスク・自動削除対象外）
SENSITIVE_KEYWORDS = [
    "契約", "契約書", "請求", "請求書", "見積", "発注", "精算", "売上",
    "決算", "会計", "税務", "投資", "資本政策", "J-KISS", "株主",
    "取締役会", "議事録", "原稿", "ネーム", "プロット",
    "webtoon", "WEBTOON", "漫画", "マンガ", "素材", "元データ",
    "納品", "ライセンス", "許諾", "NDA", "秘密保持",
]

# ============================================================
# 調査パラメータ
# ============================================================

LARGE_FILE_MIN_MB = 100          # 大容量ファイルの閾値（MB）
LARGE_FILE_HIGH_MB = 1024        # 高リスク判定閾値（1GB）
OLD_DOWNLOADS_DAYS = 30          # Downloadsフォルダの古さ判定（日）
OLD_SCREENSHOT_DAYS = 90         # スクリーンショットの古さ判定（日）
DUPLICATE_MIN_SIZE_MB = 1        # 重複ファイル検出の最小サイズ（MB）

# 古いインストーラー拡張子
INSTALLER_EXTENSIONS = {".dmg", ".pkg", ".mpkg", ".iso"}
ARCHIVE_EXTENSIONS = {".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar", ".tar.gz", ".tgz"}

# 開発環境の大容量ディレクトリパターン
DEV_DIR_PATTERNS = [
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".gradle",
    ".m2",
    "DerivedData",
    "xcuserdata",
    "Pods",
    ".docker",
]

DEV_LARGE_FILE_PATTERNS = [
    ".pyc",
    ".class",
]

# ============================================================
# ユーティリティ関数
# ============================================================

def get_size_mb(path: Path) -> float:
    """ファイルサイズをMBで返す"""
    try:
        return path.stat().st_size / (1024 * 1024)
    except Exception:
        return 0.0

def get_size_gb(size_mb: float) -> float:
    return round(size_mb / 1024, 4)

def get_mtime(path: Path) -> str:
    try:
        ts = path.stat().st_mtime
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    except Exception:
        return "不明"

def days_old(path: Path) -> int:
    try:
        ts = path.stat().st_mtime
        delta = datetime.datetime.now() - datetime.datetime.fromtimestamp(ts)
        return delta.days
    except Exception:
        return 0

def is_excluded(path: Path) -> bool:
    """除外対象パスかどうか判定"""
    path_str = str(path)
    for excl in EXCLUDED_PATHS:
        if path_str.startswith(excl):
            return True
    for cloud in CLOUD_PATTERNS:
        if cloud.lower() in path_str.lower():
            return True
    return False

def is_sensitive(path: Path) -> bool:
    """機密・業務ファイルかどうか判定"""
    name = path.name
    for kw in SENSITIVE_KEYWORDS:
        if kw.lower() in name.lower():
            return True
    return False

def sha256_of_file(path: Path, chunk_size: int = 65536) -> str | None:
    """ファイルのSHA256ハッシュを返す（エラー時はNone）"""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while chunk := f.read(chunk_size):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None

def safe_iterdir(path: Path):
    """PermissionError等をスキップして安全にディレクトリを走査"""
    try:
        yield from path.iterdir()
    except PermissionError:
        pass
    except Exception:
        pass

def walk_safe(root: Path):
    """安全なwalk（除外パスをスキップ）"""
    if is_excluded(root):
        return
    try:
        for item in root.iterdir():
            if is_excluded(item):
                continue
            if item.is_symlink():
                continue
            if item.is_file():
                yield item
            elif item.is_dir():
                yield from walk_safe(item)
    except PermissionError:
        pass
    except Exception:
        pass

# ============================================================
# メイン調査関数
# ============================================================

def get_disk_usage():
    """ディスク使用量を取得"""
    total, used, free = shutil.disk_usage("/")
    return {
        "total_gb": round(total / (1024**3), 2),
        "used_gb": round(used / (1024**3), 2),
        "free_gb": round(free / (1024**3), 2),
        "used_pct": round(used / total * 100, 1),
    }

def scan_large_files(min_mb: float = LARGE_FILE_MIN_MB) -> list[dict]:
    """大容量ファイルのスキャン"""
    print(f"  📦 大容量ファイルをスキャン中（>{min_mb}MB）...")
    results = []
    for root in SCAN_ROOTS:
        for f in walk_safe(root):
            try:
                size_mb = get_size_mb(f)
                if size_mb >= min_mb:
                    sensitive = is_sensitive(f)
                    ext = f.suffix.lower()

                    # リスク判定
                    if sensitive:
                        risk = "高"
                        auto_delete = "FALSE"
                        reason = "機密・業務関連キーワードを含む"
                        action = "削除非推奨"
                    elif str(f).startswith(str(HOME / "Library")):
                        risk = "高"
                        auto_delete = "FALSE"
                        reason = "~/Library配下のシステムファイル"
                        action = "削除非推奨"
                    elif size_mb >= LARGE_FILE_HIGH_MB:
                        risk = "中"
                        auto_delete = "FALSE"
                        reason = f"1GB以上の大容量ファイル"
                        action = "内容確認後に削除判断"
                    else:
                        risk = "中"
                        auto_delete = "FALSE"
                        reason = f"{min_mb}MB以上の大容量ファイル"
                        action = "内容確認後に削除判断"

                    results.append({
                        "分類": "大容量ファイル",
                        "ファイルパス": str(f),
                        "ファイル名": f.name,
                        "拡張子": ext,
                        "容量_MB": round(size_mb, 2),
                        "容量_GB": get_size_gb(size_mb),
                        "最終更新日": get_mtime(f),
                        "削除リスク": risk,
                        "推奨アクション": action,
                        "理由": reason,
                        "自動削除対象": auto_delete,
                        "備考": "",
                    })
            except Exception:
                pass
    return results

def scan_downloads() -> list[dict]:
    """Downloadsフォルダのスキャン"""
    print(f"  ⬇️  Downloadsフォルダをスキャン中...")
    results = []
    dl = HOME / "Downloads"
    if not dl.exists():
        return results

    for f in walk_safe(dl):
        try:
            size_mb = get_size_mb(f)
            ext = f.suffix.lower()
            age = days_old(f)
            sensitive = is_sensitive(f)

            if sensitive:
                risk = "高"
                auto_delete = "FALSE"
                reason = "機密・業務関連キーワードを含む"
                action = "削除非推奨"
                category = "Downloads（機密）"
            elif ext in INSTALLER_EXTENSIONS and age >= OLD_DOWNLOADS_DAYS:
                risk = "低"
                auto_delete = "TRUE"
                reason = f"Downloadsフォルダ内の{age}日前のインストーラー"
                action = "削除候補（ゴミ箱へ移動可）"
                category = "古いインストーラー（DMG/PKG）"
            elif ext in ARCHIVE_EXTENSIONS and age >= OLD_DOWNLOADS_DAYS:
                risk = "低"
                auto_delete = "TRUE"
                reason = f"Downloadsフォルダ内の{age}日前のアーカイブファイル"
                action = "削除候補（ゴミ箱へ移動可）"
                category = "古いアーカイブ（ZIP等）"
            elif age >= OLD_DOWNLOADS_DAYS and size_mb >= 50:
                risk = "中"
                auto_delete = "FALSE"
                reason = f"Downloadsフォルダ内の{age}日前の大容量ファイル"
                action = "内容確認後に削除判断"
                category = "Downloads（古い大容量ファイル）"
            else:
                continue  # 小さい・新しいファイルはスキップ

            results.append({
                "分類": category,
                "ファイルパス": str(f),
                "ファイル名": f.name,
                "拡張子": ext,
                "容量_MB": round(size_mb, 2),
                "容量_GB": get_size_gb(size_mb),
                "最終更新日": get_mtime(f),
                "削除リスク": risk,
                "推奨アクション": action,
                "理由": reason,
                "自動削除対象": auto_delete,
                "備考": f"経過日数:{age}日",
            })
        except Exception:
            pass
    return results

def scan_desktop() -> list[dict]:
    """Desktopの大容量ファイルをスキャン"""
    print(f"  🖥️  Desktopをスキャン中...")
    results = []
    desktop = HOME / "Desktop"
    if not desktop.exists():
        return results

    for f in walk_safe(desktop):
        try:
            size_mb = get_size_mb(f)
            if size_mb < 100:
                continue
            ext = f.suffix.lower()
            sensitive = is_sensitive(f)
            age = days_old(f)

            if sensitive:
                risk = "高"
                auto_delete = "FALSE"
                reason = "機密・業務関連キーワードを含む"
                action = "削除非推奨"
            elif size_mb >= LARGE_FILE_HIGH_MB:
                risk = "中"
                auto_delete = "FALSE"
                reason = f"Desktop内の1GB以上のファイル（{age}日前）"
                action = "内容確認後に削除判断"
            else:
                risk = "中"
                auto_delete = "FALSE"
                reason = f"Desktop内の大容量ファイル（{age}日前）"
                action = "内容確認後に削除判断"

            results.append({
                "分類": "Desktop大容量ファイル",
                "ファイルパス": str(f),
                "ファイル名": f.name,
                "拡張子": ext,
                "容量_MB": round(size_mb, 2),
                "容量_GB": get_size_gb(size_mb),
                "最終更新日": get_mtime(f),
                "削除リスク": risk,
                "推奨アクション": action,
                "理由": reason,
                "自動削除対象": auto_delete,
                "備考": f"経過日数:{age}日",
            })
        except Exception:
            pass
    return results

def scan_movies() -> list[dict]:
    """Moviesフォルダの大容量動画をスキャン"""
    print(f"  🎬 Moviesフォルダをスキャン中...")
    results = []
    movies = HOME / "Movies"
    if not movies.exists():
        return results

    video_exts = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".wmv", ".flv", ".webm",
                  ".mpg", ".mpeg", ".ts", ".mts", ".m2ts", ".vob", ".3gp"}

    for f in walk_safe(movies):
        try:
            ext = f.suffix.lower()
            if ext not in video_exts:
                continue
            size_mb = get_size_mb(f)
            if size_mb < 100:
                continue
            sensitive = is_sensitive(f)
            age = days_old(f)

            if sensitive:
                risk = "高"
                auto_delete = "FALSE"
                reason = "機密・業務関連キーワードを含む（制作素材の可能性）"
                action = "削除非推奨"
            elif size_mb >= LARGE_FILE_HIGH_MB:
                risk = "中"
                auto_delete = "FALSE"
                reason = f"Movies内の1GB以上の動画ファイル（{age}日前）"
                action = "内容確認後に削除判断"
            else:
                risk = "中"
                auto_delete = "FALSE"
                reason = f"Movies内の大容量動画（{age}日前）"
                action = "内容確認後に削除判断"

            results.append({
                "分類": "大容量動画（Movies）",
                "ファイルパス": str(f),
                "ファイル名": f.name,
                "拡張子": ext,
                "容量_MB": round(size_mb, 2),
                "容量_GB": get_size_gb(size_mb),
                "最終更新日": get_mtime(f),
                "削除リスク": risk,
                "推奨アクション": action,
                "理由": reason,
                "自動削除対象": auto_delete,
                "備考": f"経過日数:{age}日",
            })
        except Exception:
            pass
    return results

def scan_screenshots() -> list[dict]:
    """古いスクリーンショットをスキャン"""
    print(f"  📸 スクリーンショットをスキャン中...")
    results = []
    screenshot_dirs = [
        HOME / "Desktop",
        HOME / "Downloads",
        HOME / "Documents",
        HOME / "Pictures" / "Screenshots",
        HOME / "Pictures",
    ]
    # スクリーンショットファイル名パターン
    ss_prefixes = ("スクリーンショット", "Screen Shot", "Screenshot", "screenshot", "スクショ")

    seen = set()
    for ss_dir in screenshot_dirs:
        if not ss_dir.exists():
            continue
        for f in walk_safe(ss_dir):
            if str(f) in seen:
                continue
            seen.add(str(f))
            try:
                name = f.name
                ext = f.suffix.lower()
                if ext not in {".png", ".jpg", ".jpeg"}:
                    continue
                if not any(name.startswith(p) or name.lower().startswith(p.lower()) for p in ss_prefixes):
                    continue

                age = days_old(f)
                size_mb = get_size_mb(f)

                if age >= OLD_SCREENSHOT_DAYS:
                    results.append({
                        "分類": "古いスクリーンショット",
                        "ファイルパス": str(f),
                        "ファイル名": name,
                        "拡張子": ext,
                        "容量_MB": round(size_mb, 2),
                        "容量_GB": get_size_gb(size_mb),
                        "最終更新日": get_mtime(f),
                        "削除リスク": "低",
                        "推奨アクション": "削除候補（ゴミ箱へ移動可）",
                        "理由": f"{age}日前のスクリーンショット",
                        "自動削除対象": "TRUE",
                        "備考": f"経過日数:{age}日",
                    })
            except Exception:
                pass
    return results

def scan_trash() -> list[dict]:
    """ゴミ箱内のファイルをスキャン"""
    print(f"  🗑️  ゴミ箱をスキャン中...")
    results = []
    if not TRASH_PATH.exists():
        return results

    total_size = 0
    count = 0
    for f in safe_iterdir(TRASH_PATH):
        try:
            if f.is_file():
                size_mb = get_size_mb(f)
                total_size += size_mb
                count += 1
                results.append({
                    "分類": "ゴミ箱内ファイル",
                    "ファイルパス": str(f),
                    "ファイル名": f.name,
                    "拡張子": f.suffix.lower(),
                    "容量_MB": round(size_mb, 2),
                    "容量_GB": get_size_gb(size_mb),
                    "最終更新日": get_mtime(f),
                    "削除リスク": "低",
                    "推奨アクション": "ゴミ箱を空にすることで解放可能",
                    "理由": "ゴミ箱内のファイル（既にゴミ箱済み）",
                    "自動削除対象": "FALSE",
                    "備考": "Finder→ゴミ箱を空にする で削除してください",
                })
        except Exception:
            pass
    return results

def scan_dev_dirs() -> list[dict]:
    """開発環境の大容量ディレクトリをスキャン"""
    print(f"  💻 開発環境データをスキャン中...")
    results = []
    seen_dirs = set()

    def get_dir_size(d: Path) -> float:
        total = 0
        for f in walk_safe(d):
            try:
                total += f.stat().st_size
            except Exception:
                pass
        return total / (1024 * 1024)

    for root in SCAN_ROOTS:
        for dirpath, dirnames, _ in os.walk(str(root)):
            dp = Path(dirpath)
            if is_excluded(dp):
                dirnames.clear()
                continue
            for dn in list(dirnames):
                if dn in DEV_DIR_PATTERNS:
                    full = dp / dn
                    if str(full) in seen_dirs:
                        continue
                    seen_dirs.add(str(full))
                    try:
                        size_mb = get_dir_size(full)
                        if size_mb < 10:
                            continue
                        age = days_old(full)

                        category_map = {
                            "node_modules": "Node.js（node_modules）",
                            ".venv": "Python仮想環境（.venv）",
                            "venv": "Python仮想環境（venv）",
                            "__pycache__": "Pythonキャッシュ（__pycache__）",
                            ".gradle": "Gradleキャッシュ（.gradle）",
                            ".m2": "Mavenリポジトリ（.m2）",
                            "DerivedData": "Xcodeビルドデータ（DerivedData）",
                            "xcuserdata": "Xcodeユーザーデータ",
                            "Pods": "CocoaPodsキャッシュ",
                            ".docker": "Dockerデータ",
                        }
                        category = category_map.get(dn, f"開発環境（{dn}）")

                        results.append({
                            "分類": category,
                            "ファイルパス": str(full),
                            "ファイル名": dn,
                            "拡張子": "（フォルダ）",
                            "容量_MB": round(size_mb, 2),
                            "容量_GB": get_size_gb(size_mb),
                            "最終更新日": get_mtime(full),
                            "削除リスク": "中",
                            "推奨アクション": "プロジェクト不要時に削除可能",
                            "理由": f"開発ツールの再生成可能なキャッシュ・ビルドデータ（{age}日前）",
                            "自動削除対象": "FALSE",
                            "備考": f"削除後は npm install / pip install 等で再生成可能",
                        })
                    except Exception:
                        pass

    return results

def scan_duplicates() -> list[dict]:
    """重複ファイルをSHA256で検出"""
    print(f"  🔍 重複ファイルをスキャン中（時間がかかる場合があります）...")
    results = []

    # サイズ→ファイルリスト のマッピング（まずサイズで絞り込み）
    size_map: dict[int, list[Path]] = defaultdict(list)

    for root in SCAN_ROOTS:
        for f in walk_safe(root):
            try:
                size = f.stat().st_size
                if size < DUPLICATE_MIN_SIZE_MB * 1024 * 1024:
                    continue
                if is_excluded(f):
                    continue
                size_map[size].append(f)
            except Exception:
                pass

    # 同サイズのファイルがある場合だけSHA256でハッシュ比較
    hash_map: dict[str, list[Path]] = defaultdict(list)
    for size, files in size_map.items():
        if len(files) < 2:
            continue
        for f in files:
            h = sha256_of_file(f)
            if h:
                hash_map[h].append(f)

    # 重複グループを処理
    for h, files in hash_map.items():
        if len(files) < 2:
            continue

        # 残すファイルの選定（名前が短い → 更新日が古い → パスが浅い）
        def sort_key(p: Path):
            try:
                mtime = p.stat().st_mtime
            except Exception:
                mtime = 0
            return (len(p.name), mtime, len(p.parts))

        sorted_files = sorted(files, key=sort_key)
        keep = sorted_files[0]
        duplicates = sorted_files[1:]

        for dup in duplicates:
            size_mb = get_size_mb(dup)
            sensitive = is_sensitive(dup)

            if sensitive:
                risk = "高"
                auto_delete = "FALSE"
                action = "削除非推奨"
                reason = "重複ファイルだが機密・業務関連キーワードを含む"
            else:
                risk = "低"
                auto_delete = "TRUE"
                action = "削除候補（ゴミ箱へ移動可）"
                reason = f"重複ファイル（保持元: {keep.name}）"

            results.append({
                "分類": "重複ファイル",
                "ファイルパス": str(dup),
                "ファイル名": dup.name,
                "拡張子": dup.suffix.lower(),
                "容量_MB": round(size_mb, 2),
                "容量_GB": get_size_gb(size_mb),
                "最終更新日": get_mtime(dup),
                "削除リスク": risk,
                "推奨アクション": action,
                "理由": reason,
                "自動削除対象": auto_delete,
                "備考": f"保持するファイル: {keep}",
            })
    return results

def scan_xcode_simulators() -> list[dict]:
    """Xcodeシミュレータデータのスキャン"""
    print(f"  📱 iPhone/iPad バックアップ候補をスキャン中...")
    results = []

    # iTunes / Finderバックアップ
    backup_paths = [
        HOME / "Library" / "Application Support" / "MobileSync" / "Backup",
    ]

    for bp in backup_paths:
        if not bp.exists():
            continue
        for d in safe_iterdir(bp):
            if not d.is_dir():
                continue
            try:
                size_mb = sum(
                    f.stat().st_size for f in walk_safe(d)
                ) / (1024 * 1024)
                age = days_old(d)
                results.append({
                    "分類": "iPhone/iPadバックアップ",
                    "ファイルパス": str(d),
                    "ファイル名": d.name,
                    "拡張子": "（フォルダ）",
                    "容量_MB": round(size_mb, 2),
                    "容量_GB": get_size_gb(size_mb),
                    "最終更新日": get_mtime(d),
                    "削除リスク": "中",
                    "推奨アクション": "Finder（またはiTunes）のバックアップ管理から削除推奨",
                    "理由": f"iPhone/iPadのバックアップデータ（{age}日前）",
                    "自動削除対象": "FALSE",
                    "備考": "Finder→デバイス→バックアップを管理 から削除してください",
                })
            except Exception:
                pass

    # Xcodeシミュレータ
    sim_path = HOME / "Library" / "Developer" / "CoreSimulator" / "Devices"
    if sim_path.exists():
        total_mb = 0
        count = 0
        for d in safe_iterdir(sim_path):
            if d.is_dir():
                try:
                    size_mb = sum(
                        f.stat().st_size for f in walk_safe(d)
                    ) / (1024 * 1024)
                    total_mb += size_mb
                    count += 1
                except Exception:
                    pass
        if total_mb > 100:
            results.append({
                "分類": "Xcodeシミュレータデータ",
                "ファイルパス": str(sim_path),
                "ファイル名": "CoreSimulator/Devices",
                "拡張子": "（フォルダ）",
                "容量_MB": round(total_mb, 2),
                "容量_GB": get_size_gb(total_mb),
                "最終更新日": get_mtime(sim_path),
                "削除リスク": "中",
                "推奨アクション": "Xcode→Preferences→Components→Simulators から不要なものを削除",
                "理由": f"Xcodeシミュレータデータ（{count}デバイス分）",
                "自動削除対象": "FALSE",
                "備考": "xcrun simctl delete unavailable でも削除可能",
            })

    return results

# ============================================================
# CSV出力
# ============================================================

CSV_COLUMNS = [
    "ID", "分類", "ファイルパス", "ファイル名", "拡張子",
    "容量_MB", "容量_GB", "最終更新日", "削除リスク",
    "推奨アクション", "理由", "自動削除対象", "備考"
]

def write_csv(rows: list[dict], output_path: Path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for i, row in enumerate(rows, 1):
            row["ID"] = i
            writer.writerow({col: row.get(col, "") for col in CSV_COLUMNS})
    print(f"\n✅ CSVを出力しました: {output_path}")

# ============================================================
# サマリー表示
# ============================================================

def print_summary(rows: list[dict], disk: dict):
    print("\n" + "="*60)
    print("📊 ストレージ調査サマリー")
    print("="*60)
    print(f"  ディスク容量: {disk['total_gb']} GB")
    print(f"  使用済み:     {disk['used_gb']} GB ({disk['used_pct']}%)")
    print(f"  空き:         {disk['free_gb']} GB")
    print()

    # 分類ごとの集計
    category_stats: dict[str, dict] = defaultdict(lambda: {"件数": 0, "容量_MB": 0})
    total_low_risk_auto = 0
    total_low_risk_auto_mb = 0

    for row in rows:
        cat = row["分類"]
        category_stats[cat]["件数"] += 1
        category_stats[cat]["容量_MB"] += row.get("容量_MB", 0)
        if row.get("削除リスク") == "低" and row.get("自動削除対象") == "TRUE":
            total_low_risk_auto += 1
            total_low_risk_auto_mb += row.get("容量_MB", 0)

    print("📋 分類別集計:")
    for cat, stats in sorted(category_stats.items(), key=lambda x: -x[1]["容量_MB"]):
        gb = round(stats["容量_MB"] / 1024, 2)
        print(f"  {cat[:30]:30s} {stats['件数']:5d}件  {stats['容量_MB']:10.1f} MB  ({gb} GB)")

    total_mb = sum(r.get("容量_MB", 0) for r in rows)
    print(f"\n  合計候補: {len(rows)}件 / {total_mb:.1f} MB ({round(total_mb/1024, 2)} GB)")
    print(f"\n  ⚡ 低リスク・即削除候補: {total_low_risk_auto}件 / {total_low_risk_auto_mb:.1f} MB ({round(total_low_risk_auto_mb/1024, 2)} GB)")
    print("="*60)

# ============================================================
# メイン実行
# ============================================================

def main():
    print("="*60)
    print("🔍 Mac ストレージ調査スクリプト")
    print("   ※調査・CSV出力のみ実行します（削除は一切しません）")
    print("="*60)
    print()

    if platform.system() != "Darwin":
        print("⚠️  このスクリプトはmacOS専用です。")
        sys.exit(1)

    disk = get_disk_usage()
    print(f"💾 現在のディスク状況:")
    print(f"   合計: {disk['total_gb']} GB  使用: {disk['used_gb']} GB  空き: {disk['free_gb']} GB ({disk['used_pct']}% 使用中)")
    print()

    all_rows: list[dict] = []

    print("📡 スキャン開始...")
    all_rows += scan_downloads()
    all_rows += scan_desktop()
    all_rows += scan_movies()
    all_rows += scan_screenshots()
    all_rows += scan_large_files(min_mb=LARGE_FILE_MIN_MB)
    all_rows += scan_trash()
    all_rows += scan_dev_dirs()
    all_rows += scan_xcode_simulators()
    all_rows += scan_duplicates()

    # 重複排除（同一パスが複数分類で検出される場合）
    seen_paths = set()
    unique_rows = []
    for row in all_rows:
        fp = row.get("ファイルパス", "")
        # 重複ファイルは別パスなので除外しない
        if fp in seen_paths and row.get("分類") != "重複ファイル":
            continue
        seen_paths.add(fp)
        unique_rows.append(row)

    # 容量の大きい順にソート
    unique_rows.sort(key=lambda r: r.get("容量_MB", 0), reverse=True)

    # CSV出力
    write_csv(unique_rows, OUTPUT_CSV)

    # サマリー表示
    print_summary(unique_rows, disk)

    print(f"\n📄 次のステップ:")
    print(f"   1. {OUTPUT_CSV} をExcel/Numbersで開いて内容を確認してください")
    print(f"   2. 削除してもよいファイルの「自動削除対象」列を確認してください")
    print(f"   3. 問題なければ mac_trash_mover.py を実行してください")
    print(f"\n⚠️  重要: このスクリプトはファイルを一切削除・移動しません")

if __name__ == "__main__":
    main()
