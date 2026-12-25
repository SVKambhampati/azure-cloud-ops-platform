// CloudOps platform: Event Hubs + Table storage + Flex Consumption Function App + App Insights.
// Deploy: az deployment group create -g <rg> -f infra/main.bicep -p dashboardOrigin=https://<your-site>
param location string = resourceGroup().location
param prefix string = 'cloudops'
@description('Origin allowed by CORS for the dashboard')
param dashboardOrigin string = 'http://localhost:5173'

var suffix = uniqueString(resourceGroup().id)
var hubName = 'cloud-ops-events'

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: take('${prefix}${suffix}', 24)
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: { minimumTlsVersion: 'TLS1_2', allowBlobPublicAccess: false, supportsHttpsTrafficOnly: true }
}

resource deployContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  name: '${storage.name}/default/deployments'
}

resource ehNamespace 'Microsoft.EventHub/namespaces@2024-01-01' = {
  name: '${prefix}-eh-${suffix}'
  location: location
  sku: { name: 'Standard', tier: 'Standard', capacity: 1 }
  properties: { minimumTlsVersion: '1.2' }
}

resource hub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' = {
  parent: ehNamespace
  name: hubName
  // Ingest partitions by service, so each partition's consumer owns its services' detector state.
  properties: { partitionCount: 4, messageRetentionInDays: 1 }
}

// Least privilege: the HTTP ingest can only send, the consumer can only listen.
resource sendRule 'Microsoft.EventHub/namespaces/eventhubs/authorizationRules@2024-01-01' = {
  parent: hub
  name: 'ingest-send'
  properties: { rights: ['Send'] }
}

resource listenRule 'Microsoft.EventHub/namespaces/eventhubs/authorizationRules@2024-01-01' = {
  parent: hub
  name: 'consumer-listen'
  properties: { rights: ['Listen'] }
}

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-logs-${suffix}'
  location: location
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 30 }
}

resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: '${prefix}-ai-${suffix}'
  location: location
  kind: 'web'
  properties: { Application_Type: 'web', WorkspaceResourceId: logs.id }
}

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: '${prefix}-plan-${suffix}'
  location: location
  sku: { name: 'FC1', tier: 'FlexConsumption' }
  kind: 'functionapp'
  properties: { reserved: true }
}

var storageConn = 'DefaultEndpointsProtocol=https;AccountName=${storage.name};AccountKey=${storage.listKeys().keys[0].value};EndpointSuffix=${environment().suffixes.storage}'

resource app 'Microsoft.Web/sites@2024-04-01' = {
  name: '${prefix}-func-${suffix}'
  location: location
  kind: 'functionapp,linux'
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${storage.properties.primaryEndpoints.blob}deployments'
          authentication: { type: 'StorageAccountConnectionString', storageAccountConnectionStringName: 'AzureWebJobsStorage' }
        }
      }
      scaleAndConcurrency: { maximumInstanceCount: 40, instanceMemoryMB: 2048 }
      runtime: { name: 'python', version: '3.12' }
    }
    siteConfig: {
      minTlsVersion: '1.2'
      cors: { allowedOrigins: [dashboardOrigin] }
      appSettings: [
        { name: 'AzureWebJobsStorage', value: storageConn }
        { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: insights.properties.ConnectionString }
        { name: 'EVENT_HUB_NAME', value: hubName }
        { name: 'EVENT_HUB_SEND_CONNECTION_STR', value: sendRule.listKeys().primaryConnectionString }
        { name: 'EVENT_HUB_LISTEN_CONNECTION_STR', value: listenRule.listKeys().primaryConnectionString }
      ]
    }
  }
  dependsOn: [deployContainer]
}

output functionAppName string = app.name
output apiBase string = 'https://${app.properties.defaultHostName}/api'
