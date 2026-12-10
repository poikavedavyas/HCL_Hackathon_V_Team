# Dot-source this script from PowerShell to start the local database and set DATABASE_URL.
$ticketProject = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$ticketDb = Join-Path $ticketProject '.local-db'
$ticketData = Join-Path $ticketDb 'data'
$ticketRuntime = Join-Path $ticketDb 'runtime'
$ticketBin = Join-Path $ticketRuntime 'Library\bin'
$ticketPort = 55432

if (!(Test-Path (Join-Path $ticketBin 'postgres.exe'))) {
    throw 'The project-local PostgreSQL runtime is missing.'
}

# The Conda runtime keeps PostgreSQL and its DLL dependencies in Library\bin.
$env:Path = "$ticketBin;$env:Path"
$ticketPasswordFile = Join-Path $ticketDb 'password'
if (!(Test-Path (Join-Path $ticketData 'PG_VERSION'))) {
    $ticketNewPassword = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
    Set-Content -LiteralPath $ticketPasswordFile -Value $ticketNewPassword -Encoding ascii
    & (Join-Path $ticketBin 'initdb.exe') -D $ticketData -U ticket_app -A scram-sha-256 --pwfile $ticketPasswordFile -E UTF8 --no-locale
    if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL initialization failed.' }
}

$ticketControl = Join-Path $ticketBin 'pg_ctl.exe'
& $ticketControl -D $ticketData status *> $null
if ($LASTEXITCODE -ne 0) {
    & $ticketControl -D $ticketData -l (Join-Path $ticketDb 'postgres.log') -o "-h 127.0.0.1 -p $ticketPort" -w start
    if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL did not start. Check .local-db\postgres.log.' }
}

$ticketPassword = (Get-Content -LiteralPath $ticketPasswordFile -Raw).Trim()
$ticketPreviousPassword = $env:PGPASSWORD
try {
    $env:PGPASSWORD = $ticketPassword
    $ticketClient = Join-Path $ticketBin 'psql.exe'
    $ticketConnection = @('-h', '127.0.0.1', '-p', $ticketPort, '-U', 'ticket_app', '-d', 'postgres')
    $ticketDatabaseExists = & $ticketClient @ticketConnection -XAt -v ON_ERROR_STOP=1 -c "SELECT 1 FROM pg_database WHERE datname = 'ticket_assistant'"
    if ($LASTEXITCODE -ne 0) { throw 'Could not connect to the local PostgreSQL database.' }
    if ($ticketDatabaseExists -ne '1') {
        & $ticketClient @ticketConnection -Xq -v ON_ERROR_STOP=1 -c 'CREATE DATABASE ticket_assistant'
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the ticket_assistant database.' }
    }
} finally {
    $env:PGPASSWORD = $ticketPreviousPassword
}
$env:DATABASE_URL = "postgresql://ticket_app:${ticketPassword}@127.0.0.1:${ticketPort}/ticket_assistant"
Clear-Variable ticketPassword
Write-Output "PostgreSQL is ready on 127.0.0.1:$ticketPort."
