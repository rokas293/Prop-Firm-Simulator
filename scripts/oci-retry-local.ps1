# Local trigger for the "OCI VM retry" workflow, for while GitHub's own schedule is unreliable.
# How it works, how to stop it, and when to remove it: docs/infra/oci-retry.md
#
#   install    copy this script to %LOCALAPPDATA%\OciVmRetry and register the scheduled task
#   uninstall  remove the task and the copy (the log stays)
#   status     show the task and the end of the log
#   run        trigger the workflow once and log the result (this is what the task calls)
#
# It holds no credentials: `gh` uses the login you already have. ASCII only (Windows PowerShell 5.1).
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet('install', 'uninstall', 'status', 'run')]
    [string]$Command
)

$ErrorActionPreference = 'Stop'

$TaskName = 'OCI VM retry trigger'
$Repo = 'rokas293/Prop-Firm-Simulator'
$Workflow = 'oci-vm-retry.yml'
$IntervalMinutes = 10
$MaxLogBytes = 64KB    # two files at most: trigger.log and trigger.log.1

$StateDir = Join-Path $env:LOCALAPPDATA 'OciVmRetry'
$InstalledScript = Join-Path $StateDir 'oci-retry-local.ps1'
$LogFile = Join-Path $StateDir 'trigger.log'

function Find-Gh {
    Get-Command gh -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
}

function Write-TriggerLog([string]$Message) {
    if ((Test-Path $LogFile) -and ((Get-Item $LogFile).Length -ge $MaxLogBytes)) {
        Move-Item -Force $LogFile "$LogFile.1"
    }
    $line = '{0}  {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
}

function Invoke-Trigger {
    New-Item -ItemType Directory -Force $StateDir | Out-Null
    $gh = Find-Gh
    if (-not $gh) {
        Write-TriggerLog 'FAILED: gh is not on PATH'
        return 1
    }
    $env:GH_PROMPT_DISABLED = '1'
    $env:GH_NO_UPDATE_NOTIFIER = '1'
    try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

    # gh writes errors to stderr; they belong in the log, not in a PowerShell exception.
    $ErrorActionPreference = 'Continue'
    $output = & $gh.Source workflow run $Workflow --repo $Repo --ref main 2>&1
    $code = $LASTEXITCODE

    $text = (@($output) | ForEach-Object { "$_".Trim() } | Where-Object { $_ }) -join ' | '
    if ($text.Length -gt 300) { $text = $text.Substring(0, 300) }
    if ($code -eq 0) { $result = 'ok' } else { $result = "FAILED (gh exit $code)" }
    Write-TriggerLog ("$result  $text".TrimEnd())
    return $code
}

function Install-Trigger {
    $gh = Find-Gh
    if (-not $gh) { throw 'gh is not on PATH. Install the GitHub CLI first.' }
    $ErrorActionPreference = 'Continue'
    & $gh.Source auth status --hostname github.com 2>&1 | Out-Null
    $loggedIn = $LASTEXITCODE -eq 0
    $ErrorActionPreference = 'Stop'
    if (-not $loggedIn) { throw 'gh is not logged in to github.com. Run: gh auth login' }

    New-Item -ItemType Directory -Force $StateDir | Out-Null
    # The task runs a copy, so switching branches in the repository cannot break it.
    if ($PSCommandPath -ne $InstalledScript) { Copy-Item -Force $PSCommandPath $InstalledScript }

    # conhost --headless: the console exists but no window is ever created (-WindowStyle Hidden still flashes one).
    $conhost = Join-Path $env:SystemRoot 'System32\conhost.exe'
    $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $arguments = '--headless "{0}" -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "{1}" run' -f $powershell, $InstalledScript

    $action = New-ScheduledTaskAction -Execute $conhost -Argument $arguments
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes($IntervalMinutes) `
        -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)
    # Interactive: only while this user is logged on, and no stored password. Limited: no elevation.
    $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) `
        -LogonType Interactive -RunLevel Limited
    # WakeToRun is off unless asked for: a sleeping PC stays asleep.
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)

    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Force `
        -Description "Starts the $Workflow GitHub workflow every $IntervalMinutes minutes. Uninstall once the Oracle VM exists: docs/infra/oci-retry.md" |
        Out-Null

    "Installed '$TaskName': every $IntervalMinutes minutes while you are logged on."
    "Log: $LogFile"
    "Remove it once the VM exists: oci-retry-local.ps1 uninstall"
}

function Uninstall-Trigger {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        "Removed the task '$TaskName'."
    } else {
        "No task '$TaskName' to remove."
    }
    if (Test-Path $InstalledScript) { Remove-Item -Force $InstalledScript }
    if (Test-Path $LogFile) { "The log stays at $LogFile" }
}

function Show-Status {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        $info = $task | Get-ScheduledTaskInfo
        "Task:        $TaskName ($($task.State))"
        "Last run:    $($info.LastRunTime)"
        "Next run:    $($info.NextRunTime)"
        "Wakes PC:    $($task.Settings.WakeToRun)"
        "Logon type:  $($task.Principal.LogonType)"
    } else {
        "Task:        not installed"
    }
    if (Test-Path $LogFile) {
        "Log:         $LogFile (last 10 lines)"
        Get-Content -Path $LogFile -Tail 10 -Encoding UTF8
    } else {
        "Log:         none yet"
    }
}

switch ($Command) {
    'install' { Install-Trigger }
    'uninstall' { Uninstall-Trigger }
    'status' { Show-Status }
    'run' { exit (Invoke-Trigger) }
}
