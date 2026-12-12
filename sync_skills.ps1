$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$SkillsSrc = Join-Path $RepoRoot "skills"
$Targets = @(
    (Join-Path $env:USERPROFILE ".gemini\config\skills"),
    (Join-Path $env:USERPROFILE ".agents\skills")
)
$SkillNames = @("blender-modeling", "substance-painter", "blender-rendering")

$totalCopied = 0
foreach ($targetRoot in $Targets) {
    New-Item -ItemType Directory -Path $targetRoot -Force | Out-Null
    foreach ($name in $SkillNames) {
        $srcDir = Join-Path $SkillsSrc $name
        $dstDir = Join-Path $targetRoot $name
        if (-not (Test-Path $srcDir)) {
            throw "Missing source skill directory: $srcDir"
        }
        $files = Get-ChildItem -Path $srcDir -Recurse -File | Where-Object {
            $_.FullName -notmatch "__pycache__" -and $_.Extension -notin @(".pyc", ".pyo", ".blend1")
        }
        foreach ($file in $files) {
            $rel = $file.FullName.Substring($srcDir.Length).TrimStart('\', '/')
            $dstFile = Join-Path $dstDir $rel
            $dstParent = Split-Path -Parent $dstFile
            if (-not (Test-Path $dstParent)) {
                New-Item -ItemType Directory -Path $dstParent -Force | Out-Null
            }
            Copy-Item -Path $file.FullName -Destination $dstFile -Force
            $totalCopied++
        }
        Write-Host "Synced $name -> $dstDir ($($files.Count) files)"
    }
}

Write-Host "Sync complete. Total file copies: $totalCopied"
