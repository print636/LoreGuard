"""Catalog metadata checks only: no installed gateway, credentials or network."""

from __future__ import annotations

import base64
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_catalog_extension_preserves_existing_models_and_private_config():
    shell = shutil.which("powershell.exe")
    if shell is None:
        pytest.skip("Windows PowerShell 5.1 catalog helper")
    helper = str(ROOT / "scripts" / "local-pro-gateway-catalog.ps1").replace("'", "''")
    script = r'''
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. '__HELPER__'
function Check([bool]$Value, [string]$Label) { if (!$Value) { throw "Check failed: $Label" } }
function Rejected([scriptblock]$Operation) {
    $failed = $false
    try { & $Operation | Out-Null } catch { $failed = $true }
    Check $failed 'unsafe input must fail'
}
$base = '{"codex-pro":[{"id":"gpt-6.1-sol","description":"keep me","thinking":{"levels":["medium","high"]}},{"id":"gpt-6-astra","created":123}],"codex-plus":[{"id":"unchanged-plus"}],"claude":[{"id":"unchanged-other"}]}'
$original = $base | ConvertFrom-Json
$after = (New-Gpt63GatewayCatalog $base) | ConvertFrom-Json
Check ($after.'codex-pro'.Count -eq 3) 'only one model appended'
$added = $after.'codex-pro'[2]
Check ($added.id -eq 'gpt-6.3-astra' -and $added.version -eq $added.id) 'exact upstream id'
Check ($added.type -eq 'openai' -and $added.owned_by -eq 'openai') 'provider metadata'
Check (!$added.PSObject.Properties['alias']) 'no alias to old model'
Check (($added.thinking.levels -join ',') -eq 'low,medium,high,xhigh,max') 'bounded reasoning levels'
Check ($added.created -eq 0) 'do not invent a release timestamp'
$after.'codex-pro' = @($after.'codex-pro' | Where-Object { $_.id -ne 'gpt-6.3-astra' })
Check (($original | ConvertTo-Json -Depth 64 -Compress) -ceq ($after | ConvertTo-Json -Depth 64 -Compress)) 'all original metadata unchanged'
Rejected { New-Gpt63GatewayCatalog 'not-json' }
Rejected { New-Gpt63GatewayCatalog '{"other":[]}' }
Rejected { New-Gpt63GatewayCatalog '{"codex-pro":[{"id":"old"}]}' }
Rejected { New-Gpt63GatewayCatalog '{"codex-pro":[{"id":"gpt-6.1-sol"},{"id":"gpt-6.3-astra"}]}' }
Rejected { New-Gpt63GatewayCatalog '{"codex-pro":[{"id":"gpt-6.1-sol"},{"id":"gpt-6.1-sol"}]}' }
$config = "config-version: 8`nserver:`n  host: 127.0.0.1`naccess:`n  api-keys:`n    - unit-test-placeholder`n"
$path = 'C:\Users\example\Desktop\dev\tools\Gateway\models-gpt63.json'
$extended = Add-LocalGatewayCatalogSource $config $path
$prefix = "models:`n  catalog: `"C:/Users/example/Desktop/dev/tools/Gateway/models-gpt63.json`"`n"
Check ($extended -ceq ($prefix + $config)) 'private config bytes preserved after exact prefix'
Rejected { Add-LocalGatewayCatalogSource $extended $path }
Rejected { Add-LocalGatewayCatalogSource $config 'https://remote.invalid/models-gpt63.json' }
Rejected { Add-LocalGatewayCatalogSource $config 'relative/models-gpt63.json' }
Rejected { Add-LocalGatewayCatalogSource $config 'C:\unsafe\different.json' }
Rejected { Add-LocalGatewayCatalogSource $config "C:/unsafe/`"injection/models-gpt63.json" }
Write-Output 'catalog append and private config preservation passed'
'''.replace("__HELPER__", helper)
    result = subprocess.run(
        [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
         base64.b64encode(script.encode("utf-16-le")).decode("ascii")],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "catalog append and private config preservation passed" in result.stdout


def test_launcher_catalog_is_explicit_pinned_and_does_not_change_default_model():
    source = (ROOT / "scripts" / "local-pro-gateway.ps1").read_text(encoding="utf-8")
    action = source.split("if ($Action -eq 'EnableGpt63')", 1)[1].split(
        "if ($Action -eq 'Stop')", 1
    )[0]
    assert "-Action Models" in action
    assert "'gpt-6.3-astra' -notin $taskVisibleModels" in action
    assert "$taskAuthMetadata.plan_type -eq 'pro'" in action
    assert "Stop the owned gateway" in action
    assert "202d50ff901832d8ed915db9a4f852e957ea5c2370b5f8bbfac7db226ba8b7d9" in action
    assert "2422c6b0f5fe16495320fa29456493874c1977a0/internal/registry/models/models.json" in action
    assert "$taskHandler.AllowAutoRedirect = $false" in action
    assert "$taskClient.MaxResponseContentBufferSize = 1048576" in action
    assert "configuration-backups" in action
    assert "Write-PrivateText $taskConfig $taskConfigBefore" in action
    assert "Write-PrivateText $taskManifestPath $taskManifestBefore" in action
    assert "model_catalog_sha256" in source.split("function Get-OwnedProcess", 1)[0]
    assert "-Action CodexLogin" not in action
    assert "-Action SiwcBind" not in action
    assert "OPENAI_MODEL" not in action
    assert ".env" not in action
