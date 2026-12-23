# WhatsApp Cloud API — configuración de AcidIA

Esta integración agrega Embedded Signup al dashboard. No reemplaza Twilio automáticamente: el tenant cambia a Meta Cloud API cuando termina la vinculación y se registra el número con su PIN.

## 1. Variables en el backend (Render)

Configura estas variables en el servicio de FastAPI:

- `META_APP_ID`: App ID de la aplicación de Meta existente.
- `META_APP_SECRET`: App Secret de esa misma aplicación. **Solo backend; nunca en Vercel ni en el navegador.**
- `META_VERIFY_TOKEN`: el token privado que ya se usa para verificar el webhook de Meta.
- `META_WHATSAPP_CONFIG_ID`: Configuration ID de WhatsApp Embedded Signup.
- `META_GRAPH_API_VERSION`: `v27.0` por defecto; ajusta al Graph API version disponible para tu app.
- `META_WHATSAPP_EMBEDDED_SIGNUP_VERSION`: `v5` por defecto.

También configura `BACKEND_URL` con la URL pública HTTPS del backend. No agregues secretos a variables `VITE_*`.

## 2. Configuración de Meta

En la app de AcidIA:

1. Confirma que el caso de uso WhatsApp está agregado y que el negocio/app cumplen el proceso de Tech Provider.
2. En **Facebook Login for Business → Configurations**, crea una configuración de **WhatsApp Embedded Signup** compatible con la versión seleccionada.
3. Copia el Configuration ID a `META_WHATSAPP_CONFIG_ID`.
4. Autoriza el dominio HTTPS del dashboard en los dominios permitidos de Facebook Login for Business.
5. Revisa que la configuración solicite `whatsapp_business_management` y `whatsapp_business_messaging`. El onboarding también puede requerir `business_management`.
6. En **Webhooks**, configura el objeto `whatsapp_business_account`, callback `https://TU_BACKEND/v1/meta/webhook` y el mismo `META_VERIFY_TOKEN`.
7. Suscribe `messages`. Para coexistencia con WhatsApp Business App, suscribe también `smb_message_echoes`, `account_update`, `history` y `smb_app_state_sync`. AcidIA guarda los ecos de mensajes enviados desde la app; la sincronización del historial previo todavía no está implementada.

Los permisos en Advanced Access/App Review y la verificación de Tech Provider son aprobaciones de Meta; el código no puede concederlas. Meta debe habilitar a la app como Tech Provider para que Embedded Signup acepte números existentes de WhatsApp Business App.

## 3. Conectar desde AcidIA

1. Despliega backend y frontend desde esta rama después de revisar y aprobar el PR.
2. Inicia sesión en el dashboard de AcidIA y abre **Integraciones → WhatsApp**.
3. Pulsa **Conectar WhatsApp con Meta** y completa Embedded Signup. Si el cliente ya usa WhatsApp Business App, elige ese negocio y número en el flujo de coexistencia; no debe borrar ni migrar su app.
4. Al volver, el backend intercambia el código en servidor, verifica que el número pertenezca a una cuenta autorizada y suscribe la app a los webhooks.
5. Para un número nuevo, el panel solicita un PIN de seis dígitos para registrarlo. Para un número identificado por Meta como WhatsApp Business App, se omite ese paso.

Cuando Meta confirma coexistencia, el tenant cambia a Meta Cloud API y los mensajes nuevos enviados desde WhatsApp Business App aparecen en el dashboard. Los demás tenants continúan usando su proveedor configurado.

## 4. Validación antes de producción

- Verifica que el webhook GET de Meta se valide correctamente.
- Envía un mensaje de prueba al número y confirma que aparece en el dashboard.
- Responde desde el bot y confirma el envío por Cloud API.
- Comprueba que el webhook de un número solo se asocia al tenant cuyo `meta_whatsapp_phone_number_id` coincide.
- Confirma el estado y expiración del token generado por la configuración de Embedded Signup. Si Meta entrega tokens con expiración, planifica su renovación antes de producción.
- No elimines la configuración de Twilio hasta completar pruebas y decidir la migración.

## Notas importantes

- Los tokens de acceso se guardan en `tenants.settings` y se excluyen de las respuestas públicas mediante la sanitización de settings existente. El almacenamiento actual no cifra los secretos en reposo; antes de operar como SaaS con clientes externos conviene incorporar cifrado de credenciales con una clave gestionada fuera de la base de datos.
- La acción de registro usa el PIN de verificación en dos pasos que se envía a Meta; AcidIA no lo almacena.
- La desconexión desde el panel elimina las credenciales locales de AcidIA. Para retirar la suscripción de webhooks o revocar permisos, hazlo también desde Meta Business/WhatsApp Manager.
- Esta rama no se ha desplegado y no se debe considerar validada en producción hasta ejecutar pruebas de integración reales.
