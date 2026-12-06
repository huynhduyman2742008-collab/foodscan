#!/usr/bin/env bash
set -euo pipefail

echo "============================================================"
echo "  FOODSCAN - DEPLOY LEN AZURE CONTAINER APPS (SURYA OCR)"
echo "  Goi tieu thu (Consumption): 4 vCPU, 8 GiB RAM, scale-to-0"
echo "============================================================"
echo ""

# 1. Nhap ten image GHCR (vi du: ghcr.io/ten-github/foodscan:latest)
read -rp "1) Nhap link Docker image tren GHCR (VD: ghcr.io/username/foodscan:latest): " RAW_IMAGE
GHCR_IMAGE="$(echo "${RAW_IMAGE}" | tr '[:upper:]' '[:lower:]' | xargs)"
if [[ -z "${GHCR_IMAGE}" ]]; then
  echo "[LOI] Ban chua nhap link Docker image!"
  exit 1
fi
if [[ "${GHCR_IMAGE}" != *:* ]]; then
  GHCR_IMAGE="${GHCR_IMAGE}:latest"
fi

# 2. Nhap GEMINI_API_KEY (an khi go de bao mat)
read -rsp "2) Dan GEMINI_API_KEY (se an ky tu khi dan, xong bam Enter): " GEMINI_KEY
echo ""
GEMINI_KEY="$(echo "${GEMINI_KEY}" | xargs)"
if [[ -z "${GEMINI_KEY}" ]]; then
  echo "[LOI] GEMINI_API_KEY khong duoc de trong!"
  exit 1
fi

# 3. Chon khu vuc (Azure for Students cho phep mot so region nhat dinh)
echo ""
echo "Goi y khu vuc thuong duoc phep tren Azure for Students:"
echo "  eastasia | southeastasia | japaneast | koreacentral | australiaeast | eastus | westus2 | canadacentral"
read -rp "3) Nhap region muon dat server [mac dinh: eastasia]: " LOCATION
LOCATION="$(echo "${LOCATION:-eastasia}" | tr '[:upper:]' '[:lower:]' | xargs)"

RESOURCE_GROUP="${RESOURCE_GROUP:-rg-foodscan}"
ENV_NAME="${ENV_NAME:-env-foodscan}"
APP_NAME="${APP_NAME:-foodscan}"

echo ""
echo ">> Dang cai dat tien ich Azure Container Apps & dang ky provider..."
az config set extension.use_dynamic_install=yes_without_prompt >/dev/null
az extension add --name containerapp --upgrade --only-show-errors >/dev/null 2>&1 || true
az provider register --namespace Microsoft.App --wait >/dev/null
az provider register --namespace Microsoft.OperationalInsights --wait >/dev/null

echo ">> [1/3] Tao Resource Group '${RESOURCE_GROUP}' tai '${LOCATION}'..."
if ! az group create --name "${RESOURCE_GROUP}" --location "${LOCATION}" --output none; then
  echo ""
  echo "[LOI] Khu vuc '${LOCATION}' co the bi gioi han boi chinh sach Azure for Students."
  echo "Hay chay lai script va thu region khac (VD: southeastasia, japaneast, koreacentral, eastus, westus2, canadacentral)."
  echo "Hoac xem nhanh danh sach region duoc phep bang lenh:"
  echo "  az policy assignment list --query \"[].parameters.listOfAllowedLocations.value\" -o json"
  exit 1
fi

echo ">> [2/3] Tao Container Apps Environment '${ENV_NAME}' (co the mat ~1-2 phut)..."
if ! az containerapp env show --name "${ENV_NAME}" --resource-group "${RESOURCE_GROUP}" >/dev/null 2>&1; then
  az containerapp env create \
    --name "${ENV_NAME}" \
    --resource-group "${RESOURCE_GROUP}" \
    --location "${LOCATION}" \
    --output none
fi

echo ">> [3/3] Trien khai ung dung '${APP_NAME}' (4 vCPU, 8 GiB RAM, min=0 tiet kiem chi phi)..."
if az containerapp show --name "${APP_NAME}" --resource-group "${RESOURCE_GROUP}" >/dev/null 2>&1; then
  az containerapp secret set \
    --name "${APP_NAME}" \
    --resource-group "${RESOURCE_GROUP}" \
    --secrets "gemini-api-key=${GEMINI_KEY}" \
    --output none
  az containerapp update \
    --name "${APP_NAME}" \
    --resource-group "${RESOURCE_GROUP}" \
    --image "${GHCR_IMAGE}" \
    --cpu 4.0 \
    --memory 8.0Gi \
    --min-replicas 0 \
    --max-replicas 1 \
    --set-env-vars "GEMINI_API_KEY=secretref:gemini-api-key" "FOODSCAN_PORT=7860" \
    --output none
else
  az containerapp create \
    --name "${APP_NAME}" \
    --resource-group "${RESOURCE_GROUP}" \
    --environment "${ENV_NAME}" \
    --image "${GHCR_IMAGE}" \
    --target-port 7860 \
    --ingress external \
    --cpu 4.0 \
    --memory 8.0Gi \
    --min-replicas 0 \
    --max-replicas 1 \
    --secrets "gemini-api-key=${GEMINI_KEY}" \
    --env-vars "GEMINI_API_KEY=secretref:gemini-api-key" "FOODSCAN_PORT=7860" \
    --output none
fi

FQDN="$(az containerapp show --name "${APP_NAME}" --resource-group "${RESOURCE_GROUP}" --query properties.configuration.ingress.fqdn -o tsv)"
echo ""
echo "============================================================"
echo "  THANH CONG! FoodScan (Surya OCR) da chay doc lap tren Cloud!"
echo "  Link HTTPS co dinh: https://${FQDN}"
echo "  (Lan mo dau tien doi ~20-40 giay de nap Surya OCR)"
echo "============================================================"
