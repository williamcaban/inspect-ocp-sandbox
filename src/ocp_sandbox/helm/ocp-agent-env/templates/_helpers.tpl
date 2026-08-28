{{/*
Expand the name of the chart.
*/}}
{{- define "ocp-agent-env.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
Truncated to 20 characters so that the StatefulSet pod name (<name>-0)
stays well within the 63-character k8s limit.
*/}}
{{- define "ocp-agent-env.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 20 | trimSuffix "-" }}
{{- else }}
{{- .Release.Name | trunc 20 | trimSuffix "-" }}
{{- end }}
{{- end }}

{{/*
Selector labels — used by StatefulSet, Service, and NetworkPolicy selectors.
*/}}
{{- define "ocp-agent-env.selectorLabels" -}}
app.kubernetes.io/name: {{ include "ocp-agent-env.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Common labels applied to all resources.
*/}}
{{- define "ocp-agent-env.labels" -}}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{ include "ocp-agent-env.selectorLabels" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
inspect-ocp-sandbox: {{ .Values.releaseLabel | default "true" | quote }}
{{- end }}
