# Pure catalog construction for the pinned gateway. No credentials or I/O.
function New-Gpt63GatewayCatalog([string]$BaseJson) {
    try { $taskCatalog = $BaseJson | ConvertFrom-Json -ErrorAction Stop }
    catch { throw 'Pinned base catalog is not valid JSON.' }
    if (!$taskCatalog.PSObject.Properties['codex-pro']) { throw 'Pinned base catalog has no Pro section.' }
    $taskOriginalModels = @($taskCatalog.'codex-pro')
    $taskIds = @($taskOriginalModels | ForEach-Object { $_.id })
    if ($taskIds -notcontains 'gpt-6.1-sol' -or $taskIds -contains 'gpt-6.3-astra' -or
        @($taskIds | Sort-Object -Unique).Count -ne $taskIds.Count) {
        throw 'Unexpected pinned base model definitions; no model was renamed or replaced.'
    }
    # Exact upstream ID, not an alias to an older model. Conservative text/image
    # metadata only; upstream authorization and real inference remain required.
    # Limits/reasoning levels: official GPT-6.3 Astra model reference.
    $taskAdded = [pscustomobject]@{
        id = 'gpt-6.3-astra'; object = 'model'; created = 0
        owned_by = 'openai'; type = 'openai'; display_name = 'GPT-6.3 Astra'
        version = 'gpt-6.3-astra'
        description = 'Explicit local catalog entry; upstream account authorization is still required.'
        context_length = 1050000; max_completion_tokens = 128000
        supported_parameters = @('tools')
        supportedInputModalities = @('text', 'image')
        supportedOutputModalities = @('text')
        thinking = [pscustomobject]@{ levels = @('low', 'medium', 'high', 'xhigh', 'max') }
    }
    $taskCatalog.'codex-pro' = @($taskOriginalModels) + @($taskAdded)
    return ($taskCatalog | ConvertTo-Json -Depth 64) + "`n"
}

function Add-LocalGatewayCatalogSource([string]$ConfigText, [string]$CatalogPath) {
    if ($ConfigText -match '(?m)^\s*models\s*:') {
        throw 'A model catalog is already configured; refusing to overwrite it.'
    }
    $taskNormalized = $CatalogPath.Replace('\', '/')
    # Only the exact generated basename in a normal absolute Windows path.
    if ($taskNormalized -notmatch '^[A-Za-z]:/[^"\r\n]+/models-gpt63\.json$') {
        throw 'Unsafe local catalog path.'
    }
    return "models:`n  catalog: `"$taskNormalized`"`n" + $ConfigText
}
