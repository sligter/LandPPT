{{/*
Expand the name of the chart.
*/}}
{{- define "landppt.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "landppt.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Chart label.
*/}}
{{- define "landppt.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "landppt.labels" -}}
helm.sh/chart: {{ include "landppt.chart" . }}
{{ include "landppt.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels
*/}}
{{- define "landppt.selectorLabels" -}}
app.kubernetes.io/name: {{ include "landppt.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/* Shared job volume, separate from persisted application artifacts. */}}
{{- define "landppt.pptxSpoolClaim" -}}
{{- .Values.pptxRenderer.spool.existingClaim | default (printf "%s-pptx-spool" (include "landppt.fullname" .)) -}}
{{- end -}}

{{/* RWO supports multiple Pods only on the same node as the renderer. */}}
{{- define "landppt.applicationAffinity" -}}
{{- $affinity := deepCopy .Values.affinity -}}
{{- if and .Values.pptxRenderer.enabled (has "ReadWriteOnce" .Values.pptxRenderer.spool.accessModes) -}}
{{- $labels := include "landppt.selectorLabels" . | fromYaml -}}
{{- $_ := set $labels "app.kubernetes.io/component" "pptx-renderer" -}}
{{- $term := dict "labelSelector" (dict "matchLabels" $labels) "topologyKey" "kubernetes.io/hostname" -}}
{{- $podAffinity := get $affinity "podAffinity" | default dict -}}
{{- $terms := get $podAffinity "requiredDuringSchedulingIgnoredDuringExecution" | default list -}}
{{- $_ := set $podAffinity "requiredDuringSchedulingIgnoredDuringExecution" (append $terms $term) -}}
{{- $_ := set $affinity "podAffinity" $podAffinity -}}
{{- end -}}
{{- with $affinity }}
affinity:
  {{- toYaml . | nindent 2 }}
{{- end -}}
{{- end -}}

{{/*
Secret containing the internal PostgreSQL password.
*/}}
{{- define "landppt.postgresqlSecretName" -}}
{{- if .Values.postgresql.auth.existingSecret -}}
{{ .Values.postgresql.auth.existingSecret }}
{{- else -}}
{{ include "landppt.fullname" . }}-postgresql
{{- end -}}
{{- end }}

{{/*
Key containing the internal PostgreSQL password.
*/}}
{{- define "landppt.postgresqlPasswordKey" -}}
{{- .Values.postgresql.auth.passwordKey | default "POSTGRES_PASSWORD" -}}
{{- end }}

{{/*
Database URL for cases where it is safe to render directly into a Helm-managed Secret.
For production, prefer existingSecret-based injection instead.
*/}}
{{- define "landppt.databaseUrl" -}}
{{- if .Values.postgresql.enabled -}}
postgresql://{{ .Values.postgresql.auth.username }}:{{ required "postgresql.auth.password is required when postgresql.enabled=true and postgresql.auth.existingSecret is empty" .Values.postgresql.auth.password }}@{{ include "landppt.fullname" . }}-postgresql:5432/{{ .Values.postgresql.auth.database }}
{{- else if .Values.externalDatabase.existingSecret -}}
{{- printf "" -}}
{{- else -}}
{{ required "externalDatabase.url or externalDatabase.existingSecret is required when postgresql.enabled=false" .Values.externalDatabase.url }}
{{- end -}}
{{- end }}

{{/*
DATABASE_URL environment variables without exposing internal PostgreSQL passwords in rendered manifests.
*/}}
{{- define "landppt.databaseEnv" -}}
{{- if .Values.postgresql.enabled }}
- name: POSTGRES_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ include "landppt.postgresqlSecretName" . }}
      key: {{ include "landppt.postgresqlPasswordKey" . }}
- name: DATABASE_URL
  value: {{ printf "postgresql://%s:$(POSTGRES_PASSWORD)@%s-postgresql:5432/%s" .Values.postgresql.auth.username (include "landppt.fullname" .) .Values.postgresql.auth.database | quote }}
{{- else if .Values.externalDatabase.existingSecret }}
- name: DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ .Values.externalDatabase.existingSecret }}
      key: {{ .Values.externalDatabase.urlKey | default "DATABASE_URL" }}
{{- else }}
- name: DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ include "landppt.fullname" . }}
      key: DATABASE_URL
{{- end }}
{{- end }}

{{/*
Valkey URL: internal or external.
*/}}
{{- define "landppt.valkeyUrl" -}}
{{- if .Values.valkey.enabled -}}
valkey://{{ include "landppt.fullname" . }}-valkey:6379
{{- else -}}
{{ required "externalValkey.url is required when valkey.enabled=false" .Values.externalValkey.url }}
{{- end -}}
{{- end }}

{{/*
S3 endpoint URL (in-chart RustFS when minio.enabled=true).
*/}}
{{- define "landppt.s3EndpointUrl" -}}
{{- if .Values.minio.enabled -}}
http://{{ include "landppt.fullname" . }}-minio:9000
{{- else if ne .Values.storage.backend "s3" -}}
{{ .Values.storage.s3.endpointUrl | default "" }}
{{- else -}}
{{ required "storage.s3.endpointUrl is required when minio.enabled=false and storage.backend=s3" .Values.storage.s3.endpointUrl }}
{{- end -}}
{{- end }}

{{/*
Secret containing S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY.
*/}}
{{- define "landppt.s3SecretName" -}}
{{- if .Values.storage.s3.existingSecret -}}
{{ .Values.storage.s3.existingSecret }}
{{- else -}}
{{ include "landppt.fullname" . }}
{{- end -}}
{{- end }}

{{/*
Secret containing the in-chart object store root credentials. The keys stay
MINIO_ROOT_USER / MINIO_ROOT_PASSWORD so existing secrets keep working.
*/}}
{{- define "landppt.minioSecretName" -}}
{{- if .Values.minio.auth.existingSecret -}}
{{ .Values.minio.auth.existingSecret }}
{{- else -}}
{{ include "landppt.fullname" . }}-minio
{{- end -}}
{{- end }}

{{/*
Container that waits for the in-chart object store and creates the artifact
bucket with boto3 from the LandPPT image (no separate S3 client image needed).
Usage: include "landppt.ensureBucketContainer" (dict "ctx" $ "name" "ensure-bucket")
*/}}
{{- define "landppt.ensureBucketContainer" -}}
{{- $root := .ctx -}}
- name: {{ .name }}
  image: "{{ $root.Values.image.repository }}:{{ $root.Values.image.tag | default $root.Chart.AppVersion }}"
  imagePullPolicy: {{ $root.Values.image.pullPolicy }}
  {{- with $root.Values.securityContext }}
  securityContext:
    {{- toYaml . | nindent 4 }}
  {{- end }}
  env:
    - name: S3_ENDPOINT_URL
      value: {{ include "landppt.s3EndpointUrl" $root | quote }}
    - name: S3_REGION
      value: {{ $root.Values.storage.s3.region | quote }}
    - name: S3_BUCKET
      value: {{ $root.Values.storage.s3.bucket | quote }}
    - name: S3_ACCESS_KEY_ID
      valueFrom:
        secretKeyRef:
          name: {{ include "landppt.minioSecretName" $root }}
          key: MINIO_ROOT_USER
    - name: S3_SECRET_ACCESS_KEY
      valueFrom:
        secretKeyRef:
          name: {{ include "landppt.minioSecretName" $root }}
          key: MINIO_ROOT_PASSWORD
  command:
    - /opt/venv/bin/python
    - -c
    - |
      import os, time, boto3
      from botocore.config import Config
      from botocore.exceptions import ClientError, EndpointConnectionError
      s3 = boto3.client(
          "s3",
          endpoint_url=os.environ["S3_ENDPOINT_URL"],
          region_name=os.environ["S3_REGION"],
          aws_access_key_id=os.environ["S3_ACCESS_KEY_ID"],
          aws_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
          config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 1}),
      )
      bucket = os.environ["S3_BUCKET"]
      for attempt in range(60):
          try:
              s3.head_bucket(Bucket=bucket)
              print(f"bucket {bucket} exists")
              break
          except EndpointConnectionError:
              print("waiting for object storage..."); time.sleep(2)
          except ClientError as exc:
              if exc.response.get("Error", {}).get("Code") not in ("404", "NoSuchBucket", "NotFound"):
                  raise
              s3.create_bucket(Bucket=bucket)
              print(f"bucket {bucket} created")
              break
      else:
          raise SystemExit("object storage did not become reachable")
{{- end }}
