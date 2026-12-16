<#
.SYNOPSIS
  Deploys LoopDesk to Google Cloud: Cloud Run (web + worker), Cloud SQL Postgres (pgvector),
  Secret Manager, and optionally keyless CD from GitHub (Workload Identity Federation).

.EXAMPLE
  .\deploy\gcp-setup.ps1 -Project my-project-id -RedisUrl "redis://default:PASSWORD@HOST:PORT" `
      -GitHubRepo "muralirevuri07-boop/loopdesk" -Bootstrap

Re-runnable: every step skips work that already exists. Resume after a failure with -FromStep N.
Prerequisites: gcloud CLI installed, `gcloud auth login` done, billing enabled on the project.
#>
param(
  [Parameter(Mandatory)][string]$Project,
  [Parameter(Mandatory)][string]$RedisUrl,
  [string]$Region = "asia-south1",
  [string]$GitHubRepo = "",
  [string]$GroqKey = "",
  [int]$FromStep = 1,
  [switch]$Bootstrap
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Say($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Invoke-Gcloud {
  & gcloud @args
  if ($LASTEXITCODE -ne 0) { throw "gcloud failed (exit $LASTEXITCODE): gcloud $($args[0..3] -join ' ')" }
}
function Test-Gcloud {
  $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
  & gcloud @args *> $null
  $ok = ($LASTEXITCODE -eq 0)
  $ErrorActionPreference = $old
  return $ok
}
function New-RandomSecret([int]$Length = 40) {
  -join ((48..57) + (65..90) + (97..122) | Get-Random -Count $Length | ForEach-Object { [char]$_ })
}
function Set-SecretValue([string]$Name, [string]$Value) {
  # Write to a temp file: piping a string to gcloud would append a newline to the secret.
  $tmp = [IO.Path]::GetTempFileName()
  try {
    [IO.File]::WriteAllText($tmp, $Value)
    if (Test-Gcloud secrets describe $Name) { Invoke-Gcloud secrets versions add $Name "--data-file=$tmp" | Out-Null }
    else { Invoke-Gcloud secrets create $Name --replication-policy=automatic "--data-file=$tmp" | Out-Null }
  } finally { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
}
function Initialize-Secret([string]$Name, [string]$Value) {
  if (-not (Test-Gcloud secrets describe $Name)) { Set-SecretValue $Name $Value }
}

# Fail fast on a placeholder / malformed Redis URL (the worker cannot start without a real one).
$RedisPattern = '^rediss?://([^:@/\s]*:[^@\s]+@)?[^:@/\s]+:\d+(/\d+)?$'
if ($RedisUrl -notmatch $RedisPattern -or $RedisUrl -match 'YOUR_') {
  throw "RedisUrl is not a real Redis connection URL. Expected redis://default:PASSWORD@HOST:PORT with a numeric port. Create a free database at https://redis.io/try-free and copy its real endpoint and password."
}

Invoke-Gcloud config set project $Project
$ProjectNumber = (& gcloud projects describe $Project --format="value(projectNumber)").Trim()
$Sql = "loopdesk-db"
$Repo = "loopdesk"
$Image = "${Region}-docker.pkg.dev/${Project}/${Repo}/app:latest"
$Conn = "${Project}:${Region}:${Sql}"
$RunSa = "loopdesk-run"
$RunSaEmail = "${RunSa}@${Project}.iam.gserviceaccount.com"
$ComputeSa = "${ProjectNumber}-compute@developer.gserviceaccount.com"
$Llm = if ($GroqKey) { "groq" } else { "fake" }
$EnvVars = "USE_TLS_PROXY=True,ALLOWED_HOSTS=.run.app,CSRF_TRUSTED_ORIGINS=https://*.run.app,CLOUD_SQL_CONNECTION_NAME=$Conn,DB_NAME=loopdesk,DB_USER=loopdesk,DB_CONN_MAX_AGE=60,LLM_PROVIDER=$Llm,EMBEDDING_PROVIDER=hash"
$Secrets = "SECRET_KEY=django-secret-key:latest,DB_PASSWORD=db-password:latest,REDIS_URL=redis-url:latest,LOOP_TOKEN=loop-token:latest"
if ($GroqKey) { $Secrets += ",GROQ_API_KEY=groq-api-key:latest" }

if ($FromStep -le 1) {
  Say "1/10 Enabling APIs"
  Invoke-Gcloud services enable run.googleapis.com sqladmin.googleapis.com secretmanager.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com iamcredentials.googleapis.com
}

if ($FromStep -le 2) {
  Say "2/10 Service accounts and permissions"
  if (-not (Test-Gcloud iam service-accounts describe $RunSaEmail)) {
    Invoke-Gcloud iam service-accounts create $RunSa --display-name="LoopDesk runtime"
    Start-Sleep -Seconds 15  # IAM is eventually consistent
  }
  foreach ($role in "roles/cloudsql.client", "roles/secretmanager.secretAccessor") {
    Invoke-Gcloud projects add-iam-policy-binding $Project "--member=serviceAccount:$RunSaEmail" "--role=$role" --condition=None | Out-Null
  }
  # Cloud Build runs as the Compute default service account in new projects.
  foreach ($role in "roles/cloudbuild.builds.builder", "roles/artifactregistry.writer", "roles/logging.logWriter", "roles/storage.objectAdmin") {
    Invoke-Gcloud projects add-iam-policy-binding $Project "--member=serviceAccount:$ComputeSa" "--role=$role" --condition=None | Out-Null
  }
}

if ($FromStep -le 3) {
  Say "3/10 Artifact Registry"
  if (-not (Test-Gcloud artifacts repositories describe $Repo "--location=$Region")) {
    Invoke-Gcloud artifacts repositories create $Repo --repository-format=docker "--location=$Region" --description="LoopDesk images"
  }
}

if ($FromStep -le 4) {
  Say "4/10 Cloud SQL Postgres 16 (first creation takes ~10 minutes)"
  if (-not (Test-Gcloud sql instances describe $Sql)) {
    Invoke-Gcloud sql instances create $Sql --database-version=POSTGRES_16 --edition=ENTERPRISE --tier=db-f1-micro "--region=$Region" --storage-size=10GB --storage-auto-increase --availability-type=zonal
  }
  if (-not (Test-Gcloud sql databases describe loopdesk "--instance=$Sql")) {
    Invoke-Gcloud sql databases create loopdesk "--instance=$Sql"
  }
  Initialize-Secret "db-password" (New-RandomSecret 40)
  $DbPassword = (& gcloud secrets versions access latest --secret=db-password).Trim()
  $users = & gcloud sql users list "--instance=$Sql" --format="value(name)"
  if ($users -notcontains "loopdesk") { Invoke-Gcloud sql users create loopdesk "--instance=$Sql" "--password=$DbPassword" | Out-Null }
  else { Invoke-Gcloud sql users set-password loopdesk "--instance=$Sql" "--password=$DbPassword" | Out-Null }
}

if ($FromStep -le 5) {
  Say "5/10 Secrets"
  Initialize-Secret "django-secret-key" (New-RandomSecret 60)
  Initialize-Secret "loop-token" (New-RandomSecret 48)
  Set-SecretValue "redis-url" $RedisUrl
  if ($GroqKey) { Set-SecretValue "groq-api-key" $GroqKey }
}

if ($FromStep -le 6) {
  Say "6/10 Building the container image with Cloud Build"
  Invoke-Gcloud builds submit --tag $Image .
}

if ($FromStep -le 7) {
  Say "7/10 Running database migrations (creates the pgvector extension)"
  Invoke-Gcloud run jobs deploy loopdesk-migrate "--image=$Image" "--region=$Region" "--service-account=$RunSaEmail" "--set-cloudsql-instances=$Conn" "--set-env-vars=$EnvVars" "--set-secrets=$Secrets" --command=python "--args=manage.py,migrate" --max-retries=0 --task-timeout=600
  Invoke-Gcloud run jobs execute loopdesk-migrate "--region=$Region" --wait
}

if ($FromStep -le 8) {
  Say "8/10 Deploying the web service"
  Invoke-Gcloud run deploy loopdesk-web "--image=$Image" "--region=$Region" "--service-account=$RunSaEmail" "--add-cloudsql-instances=$Conn" "--set-env-vars=$EnvVars" "--set-secrets=$Secrets" --allow-unauthenticated --memory=512Mi --cpu=1 --min-instances=0 --max-instances=3
}

if ($FromStep -le 9) {
  Say "9/10 Deploying the worker (always-on CPU, single instance so exactly one Celery Beat runs)"
  Invoke-Gcloud run deploy loopdesk-worker "--image=$Image" "--region=$Region" "--service-account=$RunSaEmail" "--add-cloudsql-instances=$Conn" "--set-env-vars=$EnvVars" "--set-secrets=$Secrets" --no-allow-unauthenticated --no-cpu-throttling --memory=512Mi --cpu=1 --min-instances=1 --max-instances=1 --command=python "--args=-m,core.worker_entry"
}

$WebUrl = (& gcloud run services describe loopdesk-web "--region=$Region" --format="value(status.url)").Trim()

if ($Bootstrap) {
  Say "Creating the first organisation, admin user and API key"
  $AdminPw = New-RandomSecret 20
  Invoke-Gcloud run jobs deploy loopdesk-bootstrap "--image=$Image" "--region=$Region" "--service-account=$RunSaEmail" "--set-cloudsql-instances=$Conn" "--set-env-vars=$EnvVars" "--set-secrets=$Secrets" --command=python "--args=manage.py,bootstrap_org,--name,Demo,--slug,demo,--admin-email,admin@loopdesk.example,--password,$AdminPw" --max-retries=0
  Invoke-Gcloud run jobs execute loopdesk-bootstrap "--region=$Region" --wait
  Write-Host "`nAdmin login (Django admin): admin@loopdesk.example / $AdminPw" -ForegroundColor Yellow
  Write-Host "Your API key is printed once in the job log. Open this page, click the latest execution, then Logs:" -ForegroundColor Yellow
  Write-Host "  https://console.cloud.google.com/run/jobs/details/${Region}/loopdesk-bootstrap/executions?project=$Project"
  Write-Host "  and copy the line: API key (shown once): ld_..."
}

if ($GitHubRepo -and $FromStep -le 10) {
  Say "10/10 Keyless GitHub -> Google Cloud deploys (Workload Identity Federation)"
  $DeploySa = "loopdesk-deployer"
  $DeploySaEmail = "${DeploySa}@${Project}.iam.gserviceaccount.com"
  if (-not (Test-Gcloud iam service-accounts describe $DeploySaEmail)) {
    Invoke-Gcloud iam service-accounts create $DeploySa --display-name="LoopDesk GitHub deployer"
    Start-Sleep -Seconds 15
  }
  foreach ($role in "roles/run.admin", "roles/cloudbuild.builds.editor", "roles/artifactregistry.writer", "roles/storage.objectAdmin", "roles/logging.viewer", "roles/serviceusage.serviceUsageConsumer") {
    Invoke-Gcloud projects add-iam-policy-binding $Project "--member=serviceAccount:$DeploySaEmail" "--role=$role" --condition=None | Out-Null
  }
  foreach ($target in $RunSaEmail, $ComputeSa) {
    Invoke-Gcloud iam service-accounts add-iam-policy-binding $target "--member=serviceAccount:$DeploySaEmail" --role=roles/iam.serviceAccountUser | Out-Null
  }
  if (-not (Test-Gcloud iam workload-identity-pools describe github --location=global)) {
    Invoke-Gcloud iam workload-identity-pools create github --location=global --display-name="GitHub Actions"
  }
  if (-not (Test-Gcloud iam workload-identity-pools providers describe github-oidc --location=global --workload-identity-pool=github)) {
    Invoke-Gcloud iam workload-identity-pools providers create-oidc github-oidc --location=global --workload-identity-pool=github "--issuer-uri=https://token.actions.githubusercontent.com" "--attribute-mapping=google.subject=assertion.sub,attribute.repository=assertion.repository" "--attribute-condition=assertion.repository=='$GitHubRepo'"
  }
  $Principal = "principalSet://iam.googleapis.com/projects/${ProjectNumber}/locations/global/workloadIdentityPools/github/attribute.repository/${GitHubRepo}"
  Invoke-Gcloud iam service-accounts add-iam-policy-binding $DeploySaEmail "--member=$Principal" --role=roles/iam.workloadIdentityUser | Out-Null
  $WifProvider = "projects/${ProjectNumber}/locations/global/workloadIdentityPools/github/providers/github-oidc"
  Write-Host "`nGitHub -> Settings -> Secrets and variables -> Actions -> VARIABLES:" -ForegroundColor Yellow
  Write-Host "  GCP_PROJECT      = $Project"
  Write-Host "  GCP_REGION       = $Region"
  Write-Host "  GCP_WIF_PROVIDER = $WifProvider"
  Write-Host "  GCP_DEPLOY_SA    = $DeploySaEmail"
}

$LoopToken = (& gcloud secrets versions access latest --secret=loop-token).Trim()
Write-Host "`n==== DONE ====" -ForegroundColor Green
Write-Host "Web URL: $WebUrl   (try $WebUrl/health)"
Write-Host "`nGitHub -> Settings -> Secrets and variables -> Actions -> SECRETS (for the 15-minute loop):" -ForegroundColor Yellow
Write-Host "  LOOP_URL   = $WebUrl"
Write-Host "  LOOP_TOKEN = $LoopToken"
Write-Host "  (optional) SLACK_WEBHOOK_URL = your Slack incoming-webhook URL"
