# WhatsApp Cloud API — conexión directa con Meta

AcidIA conecta cada negocio con Meta WhatsApp Business Platform mediante Embedded Signup. El negocio autoriza su WABA y número en Integraciones; los mensajes del tenant pasan directamente por Cloud API.

## Variables del backend

Configura en staging y producción:

- `META_APP_ID`, `META_APP_SECRET` y `META_VERIFY_TOKEN` para la app y los webhooks de Meta.
- `META_WHATSAPP_CONFIG_ID` con el Configuration ID de Facebook Login for Business.
- `META_GRAPH_API_VERSION` y `META_WHATSAPP_EMBEDDED_SIGNUP_VERSION` compatibles con esa configuración.
- `BACKEND_URL` con el origen HTTPS público del backend. En staging se acepta `STAGING_BACKEND_URL`.

No configures credenciales de proveedores externos de WhatsApp.

## Configuración en Meta

1. Confirma que el caso de uso WhatsApp está agregado y que el negocio/app cumplen el proceso de Tech Provider.
2. En **Facebook Login for Business → Configurations**, crea una configuración de **WhatsApp Embedded Signup** compatible con la versión seleccionada.
3. Copia el Configuration ID a `META_WHATSAPP_CONFIG_ID` y autoriza el dominio HTTPS del dashboard.
4. Revisa que la configuración solicite `whatsapp_business_management` y `whatsapp_business_messaging`. El onboarding también puede requerir `business_management`.
5. En **Webhooks**, configura el objeto `whatsapp_business_account`, callback `https://TU_BACKEND/v1/meta/webhook` y el mismo `META_VERIFY_TOKEN`.
6. Suscribe `messages`. Para coexistencia con WhatsApp Business App, suscribe también `smb_message_echoes`, `account_update`, `history` y `smb_app_state_sync`.

Los permisos de Advanced Access/App Review y la verificación de Tech Provider son aprobaciones de Meta. El código no puede concederlas.

## Recorrido del cliente

1. Abre Dashboard → Integraciones → WhatsApp y elige **Conectar WhatsApp con Meta**.
2. Completa Embedded Signup con el negocio Meta propietario del número.
3. AcidIA intercambia el código en el backend, valida que el `phone_number_id` pertenezca a una cuenta autorizada y suscribe la app. El callback acepta `waba_id` y `messaging_account_ids`.
4. Si Meta habilitó coexistencia para un número de WhatsApp Business App, se omite el registro normal con PIN. Para otros números, sigue el paso de registro que indique Meta.
5. Al volver, confirma en Integraciones el nombre, número y estado de conexión.

Las respuestas manuales, los links de checkout y las notificaciones de Shopify utilizan el número Cloud API conectado al tenant. El webhook asigna cada evento al tenant por `phone_number_id`.

Por ahora solo se envían mensajes de servicio dentro de las 24 horas desde el último mensaje entrante del cliente. No se usan plantillas ni se inicia una conversación fuera de esa ventana.

## Preparación para App Review

- Solicita Advanced Access solo para los permisos que utiliza la configuración y describe su uso real.
- Prepara un tenant accesible para el revisor y un negocio/número de prueba.
- Graba el recorrido desde el login en AcidIA hasta la autorización del WABA y el número conectado. Graba por separado el flujo de mensajería.
- Añade pasos de prueba reproducibles y credenciales de acceso de AcidIA en App Verification Details. No incluyas secretos de Meta en el video o las instrucciones.
- Verifica que la política de privacidad, el aviso de datos y el flujo de eliminación describan el uso de Meta WhatsApp Business Platform.

## Validación en staging

- `GET /v1/admin/whatsapp/cloud/config` reporta `ready: true` y la URL del webhook.
- `GET /v1/meta/webhook` completa el challenge de Meta y los `POST` con firma válida son aceptados.
- Embedded Signup devuelve los IDs de cuenta y número; el backend verifica la relación antes de guardar.
- El WABA queda suscrito y los eventos del número se enrutan al tenant correspondiente.
- En Integraciones se ve el número, el estado de registro y la acción para desconectar.
