<#
.SYNOPSIS  Deletes everything gcp-setup.ps1 created, so nothing keeps billing.
.EXAMPLE   .\deploy\gcp-teardown.ps1 -Project my-project-id
#>
param(
  [Parameter(Mandatory)][string]$Project,
  [string]$Region = "asia-south1"
)
$ErrorActionPreference = "Continue"
$answer = Read-Host "This DELETES LoopDesk's database, services and secrets. Type the project id ($Project) to continue"
if ($answer -ne $Project) { Write-Host "Aborted."; exit 1 }

function Remove-It($desc, [scriptblock]$cmd) {
  Write-Host "Deleting $desc ..." -ForegroundColor Cyan
  & $cmd
  if ($LASTEXITCODE -ne 0) { Write-Host "  (skipped: not found or already deleted)" -ForegroundColor DarkGray }
}

gcloud config set project $Project | Out-Null
Remove-It "web service"    { gcloud run services delete loopdesk-web "--region=$Region" --quiet }
Remove-It "worker service" { gcloud run services delete loopdesk-worker "--region=$Region" --quiet }
Remove-It "migrate job"    { gcloud run jobs delete loopdesk-migrate "--region=$Region" --quiet }
Remove-It "bootstrap job"  { gcloud run jobs delete loopdesk-bootstrap "--region=$Region" --quiet }
Remove-It "Cloud SQL instance (this deletes all data)" { gcloud sql instances delete loopdesk-db --quiet }
foreach ($s in "django-secret-key", "db-password", "redis-url", "loop-token", "groq-api-key") {
  Remove-It "secret $s" { gcloud secrets delete $s --quiet }
}
Remove-It "image repository" { gcloud artifacts repositories delete loopdesk "--location=$Region" --quiet }
Remove-It "runtime service account" { gcloud iam service-accounts delete "loopdesk-run@$Project.iam.gserviceaccount.com" --quiet }
Remove-It "deployer service account" { gcloud iam service-accounts delete "loopdesk-deployer@$Project.iam.gserviceaccount.com" --quiet }
Remove-It "GitHub identity pool" { gcloud iam workload-identity-pools delete github --location=global --quiet }
Write-Host "`nDone. Check https://console.cloud.google.com/billing to confirm nothing is still running." -ForegroundColor Green
