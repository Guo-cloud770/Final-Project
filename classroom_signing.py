"""Windows Authenticode test signing for the two locally built course executables only."""
from datetime import datetime, timezone
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

SUBJECT = "CN=Tide Paper Classroom Test Only"
INSTALLER = "Tide-Windows-x64-Classroom.exe"

# PowerShell receives paths through the environment, never as executable text.
# No key export, certificate import, global trust change or network timestamp.
_IDENTITY = r"""
$subject = 'CN=Tide Paper Classroom Test Only'
$friendly = 'Tide Paper - classroom signing only'
$store = 'Cert:\CurrentUser\My'
$now = Get-Date
$found = @(Get-ChildItem -LiteralPath $store -CodeSigningCert | Where-Object {
    $_.Subject -eq $subject -and $_.Issuer -eq $subject -and
    $_.FriendlyName -eq $friendly -and $_.HasPrivateKey -and
    $_.NotBefore -le $now -and $_.NotAfter -gt $now
})
if ($found.Count -gt 1) {throw 'More than one classroom signing certificate found.'}
if ($found.Count -eq 0) {
    $parameters = @{
        Type='CodeSigningCert'
        Subject=$subject
        FriendlyName=$friendly
        CertStoreLocation=$store
        KeyAlgorithm='RSA'
        KeyLength=3072
        HashAlgorithm='SHA256'
        KeyExportPolicy='NonExportable'
        Provider='Microsoft Software Key Storage Provider'
        KeyUsage='DigitalSignature'
        NotAfter=$now.AddYears(1)
    }
    $cert = New-SelfSignedCertificate @parameters
} else { $cert = $found[0] }
$key = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($cert)
try {
    if ($key.KeySize -lt 3072 -or $key.Key.ExportPolicy.ToString() -ne 'None') {
        throw 'A non-exportable 3072-bit or stronger classroom key is required.'
    }
} finally { $key.Dispose() }
[pscustomobject]@{
  subject=$cert.Subject
  thumbprint=$cert.Thumbprint
  expiresUTC=$cert.NotAfter.ToUniversalTime().ToString('s')+'Z'
  keyExportable=$false
} | ConvertTo-Json -Compress
"""
_SIGN = r"""
$cert = Get-Item -LiteralPath ('Cert:\CurrentUser\My\' + $env:TIDE_CERT_ID)
if ($cert.Subject -ne 'CN=Tide Paper Classroom Test Only' -or $cert.Issuer -ne $cert.Subject) {
    throw 'Expected the self-issued course certificate.'
}
if ((Get-AuthenticodeSignature -LiteralPath $env:TIDE_TARGET).Status -ne 'NotSigned') {
    throw 'Refusing to overwrite an existing signature.'
}
$null = Set-AuthenticodeSignature -LiteralPath $env:TIDE_TARGET -Certificate $cert -HashAlgorithm SHA256 -IncludeChain Signer
"""
_CHECK = r"""
$check = Get-AuthenticodeSignature -LiteralPath $env:TIDE_TARGET
if (-not $check.SignerCertificate -or $check.SignerCertificate.Thumbprint -ne $env:TIDE_CERT_ID) {
    throw 'Signer does not match classroom certificate.'
}
[pscustomobject]@{
    windowsStatus=$check.Status.ToString()
    signatureType=$check.SignatureType.ToString()
    signer=$check.SignerCertificate.Subject
    thumbprint=$check.SignerCertificate.Thumbprint
    timestamped=[bool]$check.TimeStamperCertificate
} | ConvertTo-Json -Compress
"""


def _ps(script, **extra):
    host = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = "$ErrorActionPreference='Stop';[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;\n"+script
    run = subprocess.run([str(host),"-NoProfile","-NonInteractive","-Command",command],
                         env={**os.environ, **extra},capture_output=True,encoding="utf-8-sig",
                         errors="replace",timeout=90)
    if run.returncode:
        raise RuntimeError(run.stderr.strip() or "Windows signing command failed")
    return json.loads(run.stdout)


def identity():
    # Check required build dependencies before generating a key.
    import lief
    from PyInstaller.archive.readers import CArchiveReader
    result = _ps(_IDENTITY)
    if result["subject"]!=SUBJECT or not re.fullmatch("[A-F0-9]{40}",result["thumbprint"]):
        raise RuntimeError("Unexpected certificate identity")
    return result


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify_pe(path):
    """Validate signature and PE file contents independently of the Windows root store."""
    import lief
    # Feed bytes so non-ASCII Windows user and project paths work on all LIEF builds.
    pe = lief.PE.parse(path.read_bytes())
    if pe is None or not pe.has_signatures or len(pe.signatures)!=1:
        raise ValueError("Expected one Authenticode signature")
    sig = pe.signatures[0]
    ok = lief.PE.Signature.VERIFICATION_FLAGS.OK
    if pe.verify_signature()!=ok or sig.check()!=ok:
        raise ValueError("Failed signature or PE integrity verification")
    if (sig.digest_algorithm!=lief.PE.ALGORITHMS.SHA_256
            or bytes(pe.authentihash(sig.digest_algorithm))!=bytes(sig.content_info.digest)):
        raise ValueError("Expected a matching SHA-256 Authenticode digest")


def sign(path, cert):
    if path.name not in ("Tide.exe",INSTALLER) or path.is_symlink() or not path.is_file():
        raise ValueError("Unexpected classroom build target")
    record = _ps(_SIGN+_CHECK, TIDE_CERT_ID=cert["thumbprint"], TIDE_TARGET=str(path.resolve()))
    if (record["signatureType"]!="Authenticode" or record["signer"]!=SUBJECT or
            record["windowsStatus"] in ("HashMismatch","NotSigned","NotSupportedFileFormat")):
        raise ValueError("Windows could not read the classroom signature")
    verify_pe(path)
    print("Signed and checked:",path.name,record["windowsStatus"],flush=True)
    return dict(record, filename=path.name, sha256=digest(path), integrity="verified", digest="SHA256")


def publish(root, build, cert, records, *, personal=False):
    """Publish separately from the currently running program, teacher kits and download site."""
    from PyInstaller.archive.readers import CArchiveReader
    program, setup = build/"Tide.exe",build/INSTALLER
    embedded = CArchiveReader(str(setup)).extract("Tide.exe")
    if embedded!=program.read_bytes():
        raise ValueError("Installer does not contain the signed program")
    if [r["sha256"] for r in records] != [digest(program),digest(setup)]:
        raise ValueError("The verified binaries changed during packaging")
    metadata = dict(purpose="Classroom testing only. No public trust.", certificate=cert,
                    checkedUTC=datetime.now(timezone.utc).isoformat(), files=records,
                    embeddedProgramMatches=True)
    report = build/"signature-report.json"
    report.write_text(json.dumps(metadata,indent=2)+"\n",encoding="utf-8")
    note=build/"使用说明.txt"
    note.write_text(
        "潮汐模拟盘 · Windows 原生桌面客户端 · 课程测试签名版\n\n"
        "双击安装器，安装后从桌面或开始菜单打开潮汐模拟盘。无需打开浏览器或启动网页服务。\n"
        "关闭客户端将暂停撮合、行情更新和自动交易。仅模拟交易，不连接真实券商。\n"
        "压缩包内只有安装器、验签报告和本说明。主程序作为 Tide.exe 嵌入安装器。\n"
        "两个文件都使用同一张自签名测试证书。Windows 默认不信任该证书，仍可能提示未知发布者或阻止安装。\n"
        "签名可用于课堂演示文件完整性，无法证明发布者的真实身份或软件绝对安全。\n"
        "请勿将测试证书导入受信任根或关闭系统防护。如遇威胁告警或设备策略限制，请停止并请管理员核实。\n"
        "本包无需也没有附带私钥。未使用外部时间戳服务。证书有效期至 "+cert["expiresUTC"]+"。\n"
        "签名证书指纹 "+cert["thumbprint"]+"\n"
        "安装器 SHA-256 "+records[1]["sha256"]+"\n"
        "安装版与项目便携版分别保存账户，安装不会自动迁移个人记录。\n",
        encoding="utf-8-sig")
    if personal:
        note.write_text("仅用于本人在原 Windows 账户重装，请勿转发。包含加密行情快照，不含登录令牌。\n"
                        "快照只供离线查看，不触发模拟撮合。实时更新仍需要有效的本机授权。\n\n"+
                        note.read_text(encoding="utf-8-sig"),encoding="utf-8-sig")
    dest = root/"dist"/("personal" if personal else "classroom")
    dest.mkdir(parents=True,exist_ok=True)
    for item in (program,setup,report,note):
        shutil.copyfile(item,dest/item.name)
        if digest(item)!=digest(dest/item.name):
            raise ValueError("Copy verification failed")
    with tempfile.TemporaryDirectory(dir=root) as work:
        bundle=Path(work)/("Tide-Personal-Local-Only.zip" if personal else "Tide-Native-Windows-x64.zip")
        with zipfile.ZipFile(bundle,"w",zipfile.ZIP_DEFLATED,compresslevel=5) as archive:
            for file in (setup,report,note):
                archive.write(file,file.name)
        with zipfile.ZipFile(bundle) as archive:
            if archive.testzip() or archive.read(setup.name)!=setup.read_bytes():
                raise ValueError("Bad classroom archive")
        bundle.replace(root.parent/bundle.name)
    print("Classroom build:",dest)
