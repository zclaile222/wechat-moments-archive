"""User-writable local paths, ACLs and atomic writes. Never change permissions on a chosen parent."""
import hashlib
import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from datetime import datetime
import ctypes

class Issue(Exception):pass
BASENAME="拾录资料"
MARKER=".shilu-library"
SCHEMA="ShiluLocal/1"

def digest(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def owner_acl(path):
    import win32security as sec,win32api,win32con,ntsecuritycon as ac
    token=sec.OpenProcessToken(win32api.GetCurrentProcess(),win32con.TOKEN_QUERY)
    try:user=sec.GetTokenInformation(token,sec.TokenUser)[0]
    finally:token.Close()
    rules=sec.ACL()
    for principal in (user,sec.CreateWellKnownSid(sec.WinLocalSystemSid),sec.CreateWellKnownSid(sec.WinBuiltinAdministratorsSid)):
        rules.AddAccessAllowedAceEx(sec.ACL_REVISION,ac.OBJECT_INHERIT_ACE|ac.CONTAINER_INHERIT_ACE,
                                    ac.FILE_ALL_ACCESS,principal)
    sec.SetNamedSecurityInfo(str(path),sec.SE_FILE_OBJECT,
            sec.DACL_SECURITY_INFORMATION|sec.PROTECTED_DACL_SECURITY_INFORMATION,None,None,rules,None)

def plain(p):
    return not p.is_symlink() and not (getattr(p.lstat(),'st_file_attributes',0)&0x400)

def atomic(path,content):
    tmp=path.with_name('.'+uuid.uuid4().hex+'.part')
    try:
        tmp.write_text(content,encoding="utf-8",newline="\n")
        os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)
def save(path,data):
    atomic(path,json.dumps(data,ensure_ascii=False,separators=(',',':')))
def read(path):return json.loads(path.read_text(encoding="utf-8"))

def profile():
    return Path(os.environ["LOCALAPPDATA"])/"Shilu"/"settings.json"

def default_parent():
    return Path(os.environ["LOCALAPPDATA"])/"Shilu"/"Library"

def make_library(dest,*,demo=False,check_free=True):
    base=Path(dest)
    if not base.is_absolute() or str(base).startswith(('\\\\','//')):
        raise Issue("请选择本机磁盘目录，避免网络共享。")
    base=base.resolve()
    if ctypes.windll.kernel32.GetDriveTypeW(str(base.anchor))!=3:
        raise Issue("请使用本机固定磁盘。移动介质可放安装包。")
    if len(str(base))>136:raise Issue("请使用更短的结果路径，建议 D 盘下的独立目录。")
    leaf="拾录演示资料" if demo else BASENAME
    root=base if base.name==leaf else base/leaf
    root.mkdir(exist_ok=True,parents=True)
    if not plain(root):raise Issue("资料库不能是链接或重定向目录。")
    mark=root/MARKER
    if mark.is_file():
        if not plain(mark) or mark.read_text(encoding='utf8')!=SCHEMA:
            raise Issue("资料库版本不同，请选择新的结果目录。")
    else:
        if any(root.iterdir()):raise Issue("同名文件夹已有其他文件，请选择新的父目录。")
        try:owner_acl(root)
        except Exception:raise Issue("无法为新库设置本机访问权限，请使用默认目录或本地 NTFS 分区。") from None
        atomic(mark,SCHEMA)
    if check_free and shutil.disk_usage(root).free<500*1024**2:raise Issue("可用空间少于 500 MB，请更换磁盘。")
    return root

def child(parent,name):
    if not name or Path(name).name!=name or name in ('.','..'):raise Issue("文件夹名称异常。")
    p=parent/name
    p.mkdir(exist_ok=True)
    if not plain(p) or p.resolve().parent!=parent.resolve():raise Issue("资料库子目录必须位于本地库内。")
    return p

def safe_rel(parent,rel):
    if not isinstance(rel,str) or not rel or rel.startswith(('/','\\')) or ':' in rel or '\\' in rel or '..' in rel.split('/'):
        raise Issue("记录相对路径无效。")
    p=parent/rel
    if not p.resolve().is_relative_to(parent.resolve()):raise Issue("资料位置超出了本机结果目录。")
    return p

def now():
    return datetime.now().astimezone()

