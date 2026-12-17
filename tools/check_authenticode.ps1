# Windows PowerShell 5.1 and the Windows SDK are available on the release runner.
[CmdletBinding(DefaultParameterSetName='Verify')]
param(
    [Parameter(Mandatory, ParameterSetName='Verify')][string]$Executable,
    [Parameter(Mandatory, ParameterSetName='Sign')][ValidateSet('CurrentUser', 'LocalMachine')][string]$Store,
    [Parameter(Mandatory, ParameterSetName='Sign')][Parameter(ParameterSetName='Verify')]
    [ValidatePattern('^[0-9a-fA-F]{40}$')][string]$Thumbprint
)
$ErrorActionPreference = 'Stop'
if ($PSCmdlet.ParameterSetName -eq 'Sign') {
    $cert = Get-Item -LiteralPath "Cert:\$Store\My\$Thumbprint"
    $now = Get-Date
    if (!$cert.HasPrivateKey -or $now -lt $cert.NotBefore -or $now -ge $cert.NotAfter -or
        '1.3.6.1.5.5.7.3.3' -notin $cert.EnhancedKeyUsageList.ObjectId) {
        throw 'Invalid code signing certificate'
    }
    exit 0
}

$signature = Get-AuthenticodeSignature -LiteralPath $Executable
if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or
    !$signature.SignerCertificate -or !$signature.TimeStamperCertificate) {
    throw 'Missing or untrusted signature or timestamp'
}
if ($Thumbprint -and $signature.SignerCertificate.Thumbprint -ne $Thumbprint) {
    throw 'Unexpected signer'
}

# Inspect the embedded signature with SignedCms. SignTool prints localized text and /tw
# alone also accepts legacy countersignatures. Read the PE security directory (entry 4).
Add-Type -AssemblyName System.Security
$bytes = [IO.File]::ReadAllBytes($Executable)
$header = [BitConverter]::ToInt32($bytes, 60) + 24
$security = switch ([BitConverter]::ToUInt16($bytes, $header)) {
    267 { $header + 128 }  # PE32
    523 { $header + 144 }  # PE32+
    default { throw 'Unknown PE format' }
}
$start = [BitConverter]::ToInt32($bytes, $security)
$length = [BitConverter]::ToInt32($bytes, $start)
if ($length -le 8 -or $length -gt $bytes.Length - $start -or
    [BitConverter]::ToUInt16($bytes, $start + 6) -ne 2) {
    throw 'Invalid WIN_CERTIFICATE'
}
$raw = [byte[]]::new($length - 8)
[Array]::Copy($bytes, $start + 8, $raw, 0, $raw.Length)
$cms = [System.Security.Cryptography.Pkcs.SignedCms]::new()
$cms.Decode($raw)
$signer = $cms.SignerInfos[0]
if ($signer.Certificate.Thumbprint -ne $signature.SignerCertificate.Thumbprint -or
    $signer.DigestAlgorithm.Value -ne '2.16.840.1.101.3.4.2.1') {
    throw 'Expected SHA-256 from the verified signer'
}
foreach ($attr in $signer.UnsignedAttributes) {
    if ($attr.Oid.Value -eq '1.3.6.1.4.1.311.3.3.1') {
        $stamp = [System.Security.Cryptography.Pkcs.SignedCms]::new()
        $stamp.Decode($attr.Values[0].RawData)
        if ($stamp.ContentInfo.ContentType.Value -eq '1.2.840.113549.1.9.16.1.4' -and
            $stamp.SignerInfos[0].Certificate.Thumbprint -eq $signature.TimeStamperCertificate.Thumbprint) {
            exit 0
        }
    }
}
throw 'Expected RFC 3161 timestamp'
