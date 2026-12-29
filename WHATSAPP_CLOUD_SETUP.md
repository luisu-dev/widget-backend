# WhatsApp Cloud API — conexión directa con Meta

AcidIA conecta cada negocio con Meta WhatsApp Business Platform mediante Embedded Signup. El negocio autoriza su WABA y número existente desde Integraciones; todos los mensajes entrantes y salientes del tenant pasan directamente por Cloud API.

## Variables del backend

Configura en staging y producción:

- `META_APP_ID`, `META_APP_SECRET` y `META_VERIFY_TOKEN` para la app y los webhooks de Meta.
- `META_WHATSAPP_CONFIG_ID` con el Configuration ID de Facebook Login for Business.
- `META_GRAPH_API_VERSION` y `META_WHATSAPP_EMBEDDED_SIGNUP_VERSION` compatibles con esa configuración.
- `BACKEND_URL` con el origen HTTPS público del backend. En staging se acepta `STAGING_BACKEND_URL`.

No configures credenciales de proveedores externos de WhatsApp.

## Configuración en Meta

1. En Facebook Login for Business, crea una configuración de WhatsApp Embedded Signup y guarda su Configuration ID en `META_WHATSAPP_CONFIG_ID`.
2. Autoriza el dominio HTTPS del dashboard y selecciona los permisos de WhatsApp que usa el flujo.
3. En Webhooks configura `https://TU_BACKEND/v1/meta/webhook`, usa el mismo `META_VERIFY_TOKEN` y suscribe el objeto `whatsapp_business_account` al campo `messages`.
4. Confirma el modo de conexión de números existentes que se ofrecerá a los clientes, incluido WhatsApp Business App coexistence si está habilitado para esta configuración.

## Recorrido del cliente

1. Abre Dashboard → Integraciones → WhatsApp y elige **Conectar WhatsApp con Meta**.
2. Completa Embedded Signup con el negocio Meta propietario del número.
3. AcidIA intercambia el código en el backend, valida que el `phone_number_id` pertenezca a la cuenta autorizada y suscribe la app. El callback acepta `waba_id` y el formato v5 `messaging_account_ids`.
4. Para un número que viene de WhatsApp Business App, se conserva coexistence y se omite el registro normal. Para los demás números, el cliente registra con su PIN cuando Meta lo solicita.
5. Envía un mensaje al número conectado y confirma que aparece en el dashboard y recibe la respuesta del bot.

Las respuestas manuales, los links de checkout y las notificaciones de Shopify utilizan el número Cloud API conectado al tenant. El webhook compartido asigna cada evento al tenant por `phone_number_id`.

Por ahora solo se envían mensajes de servicio dentro de las 24 horas desde el último mensaje entrante del cliente. No se usan plantillas ni se inicia una conversación fuera de esa ventana. Por eso, checkout y Shopify solo podrán enviar WhatsApp al cliente (o al teléfono del negocio) si ese destinatario ya escribió al número conectado dentro de las últimas 24 horas; si no, el backend bloquea el envío.

## Preparación para App Review

- Solicita Advanced Access solo para los permisos que utiliza la configuración y describe el uso concreto de cada uno.
- Prepara un tenant accesible para el revisor y un negocio/número de prueba con el que pueda recorrer Embedded Signup.
- Graba el recorrido desde el login en AcidIA hasta la autorización del WABA, el número conectado, un mensaje entrante y la respuesta saliente.
- Añade pasos de prueba reproducibles y credenciales de acceso de AcidIA en App Verification Details. No incluyas secretos de Meta en el video o las instrucciones.
- Verifica que la política de privacidad, el aviso de datos y el flujo de eliminación describan el uso de Meta WhatsApp Business Platform.

## Validación en staging

- `GET /v1/admin/whatsapp/cloud/config` reporta `ready: true` y la URL del webhook.
- El webhook `GET /v1/meta/webhook` completa el challenge de Meta y los `POST` con firma válida son aceptados.
- Embedded Signup devuelve `waba_id` y `phone_number_id`; el backend verifica la relación antes de guardar.
- El WABA queda suscrito y los eventos del número se enrutan al tenant correspondiente.
- Se registra el número, se recibe un mensaje y se confirma una respuesta saliente con Cloud API.
- En Integraciones se ve el número, el estado de registro y la acción de desconectar.
