from datetime import datetime, time
from io import BytesIO
import qrcode

from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.files import File
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from .models import (
    Alumno,
    Asistencia,
    CalendarioEscolar,
    DIAS_EXCEPCIONALES,
    DIAS_SEMANA,
    HorarioEscolar,
    aplicar_cierre_automatico_si_corresponde,
    es_dia_habil_escolar,
    evaluar_estado_ingreso,
    obtener_excepcion_calendario,
    obtener_horario_para_fecha,
)


def es_usuario_autorizado(user):
    return user.is_authenticated and user.is_staff


def _rango_dia_local(fecha, tz):
    inicio = timezone.make_aware(datetime.combine(fecha, time.min), tz)
    fin = timezone.make_aware(datetime.combine(fecha, time.max), tz)
    return inicio, fin


def _obtener_ingreso_dt(asistencia):
    return asistencia.fecha_hora_ingreso or asistencia.fecha_hora


def _obtener_estado_ingreso(asistencia):
    if asistencia.estado_ingreso:
        return asistencia.estado_ingreso
    if asistencia.estado in ('En buen tiempo', 'Tarde', 'Presente'):
        return 'En buen tiempo' if asistencia.estado == 'Presente' else asistencia.estado
    return 'En buen tiempo'


@csrf_exempt
def login_view(request):
    mensaje = ""
    tipo_alerta = ""

    if request.method == 'POST':
        usuario_ingresado = request.POST.get('username')
        password_ingresada = request.POST.get('password')

        user = authenticate(request, username=usuario_ingresado, password=password_ingresada)

        if user is not None:
            if user.is_staff:
                login(request, user)
                return redirect('/')
            else:
                mensaje = "⚠️ Esta cuenta no tiene permisos de administrador."
                tipo_alerta = "warning"
        else:
            mensaje = "❌ Usuario o contraseña incorrectos."
            tipo_alerta = "danger"

    alerta_html = (
        f'<div class="alert alert-{tipo_alerta} text-center fw-bold rounded-4 shadow-sm">{mensaje}</div>'
        if mensaje
        else ''
    )

    html = f"""
    <!DOCTYPE html>
    <html lang="es-AR">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Iniciar Sesión - IPET 1308</title>
        <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    </head>
    <body class="bg-light d-flex align-items-center py-5" style="min-height: 100vh;">
        <div class="container">
            <div class="row justify-content-center">
                <div class="col-md-5">
                    <div class="card shadow-lg border-0 p-4 bg-white rounded-4">
                        <div class="text-center mb-4">
                            <h2 class="fw-bold text-primary">🏫 IPET 1308</h2>
                            <p class="text-muted">Acceso Restringido - Administradores</p>
                        </div>
                        
                        {alerta_html}

                        <form method="POST">
                            <div class="mb-3">
                                <label class="form-label fw-bold">Usuario:</label>
                                <input type="text" class="form-control form-control-lg rounded-3" name="username" required autofocus>
                            </div>
                            <div class="mb-3">
                                <label class="form-label fw-bold">Contraseña:</label>
                                <input type="password" class="form-control form-control-lg rounded-3" name="password" required>
                            </div>
                            <div class="d-grid gap-2 mt-4">
                                <button type="submit" class="btn btn-primary btn-lg fw-bold rounded-3 shadow-sm">🔑 Ingresar al Sistema</button>
                                <a href="/escaner/" class="btn btn-outline-secondary rounded-3">📷 Ir al Escáner QR</a>
                            </div>
                        </form>
                    </div>
                </div>
            </div>
        </div>
    </body>
    </html>
    """
    return HttpResponse(html)


def logout_view(request):
    logout(request)
    return redirect('/login/')


@user_passes_test(es_usuario_autorizado, login_url='/login/')
def dashboard_view(request):
    total_alumnos = Alumno.objects.count()
    ahora_local = timezone.localtime(timezone.now())
    hoy = ahora_local.date()
    inicio_hoy, fin_hoy = _rango_dia_local(hoy, ahora_local.tzinfo)

    es_habil_hoy = es_dia_habil_escolar(hoy)
    excepcion_hoy = obtener_excepcion_calendario(hoy)
    horario_hoy = obtener_horario_para_fecha(hoy) if es_habil_hoy else None

    asistencias_hoy = list(
        Asistencia.objects.select_related('alumno', 'horario', 'calendario').filter(
            fecha_hora__range=(inicio_hoy, fin_hoy)
        ).order_by('-fecha_hora')
    )
    for asis in asistencias_hoy:
        aplicar_cierre_automatico_si_corresponde(
            asis,
            horario_fallback=horario_hoy,
            momento_referencia=ahora_local,
        )

    total_presentes = len(asistencias_hoy)

    filas_tabla = ""
    for asis in asistencias_hoy:
        hora_ing = timezone.localtime(_obtener_ingreso_dt(asis)).strftime('%H:%M:%S')
        estado_ing = _obtener_estado_ingreso(asis)
        hora_ret = (
            timezone.localtime(asis.fecha_hora_retiro).strftime('%H:%M:%S')
            if asis.fecha_hora_retiro
            else "--:--:--"
        )

        if asis.estado == 'Retirado':
            badge_color = "info text-dark"
        elif estado_ing == 'Tarde':
            badge_color = "warning text-dark"
        elif asis.estado == 'Ausente':
            badge_color = "danger"
        else:
            badge_color = "success"

        filas_tabla += f"""
        <tr>
            <td class="fw-bold">{asis.alumno.apellido}, {asis.alumno.nombre}</td>
            <td><code>{asis.alumno.codigo_identificador}</code></td>
            <td><span class="badge bg-{badge_color} px-3 py-2">{asis.estado}</span> <small class="text-muted">({estado_ing})</small></td>
            <td>Ingreso: <b>{hora_ing}</b> | Retiro: <b>{hora_ret}</b></td>
        </tr>
        """

    motivo_cal = f" ({excepcion_hoy.descripcion})" if excepcion_hoy and excepcion_hoy.descripcion else ""

    if not filas_tabla:
        if not es_habil_hoy:
            filas_tabla = f"<tr><td colspan='4' class='text-center text-muted py-4'>Hoy figura como día no hábil / sin clases{motivo_cal}.</td></tr>"
        else:
            filas_tabla = "<tr><td colspan='4' class='text-center text-muted py-4'>No hay registros de asistencia todavía en el día de hoy.</td></tr>"

    if not es_habil_hoy:
        aviso_dia = f'<div class="alert alert-warning fw-bold rounded-4 mb-4">📅 Hoy figura como DÍA NO HÁBIL / SIN CLASES{motivo_cal}.</div>'
    elif horario_hoy:
        aviso_dia = (
            f'<div class="alert alert-info fw-semibold rounded-4 mb-4">'
            f'🕒 Horario de hoy ({horario_hoy.dia_semana}{motivo_cal}): '
            f'Ingreso <b>{horario_hoy.hora_entrada.strftime("%H:%M")}</b> '
            f'(Tolerancia: <b>{horario_hoy.tolerancia_minutos} min</b>) — '
            f'Salida <b>{horario_hoy.hora_salida.strftime("%H:%M")}</b>'
            f'</div>'
        )
    else:
        aviso_dia = f'<div class="alert alert-secondary fw-semibold rounded-4 mb-4">🕒 Día hábil{motivo_cal} sin horario cargado en HorarioEscolar.</div>'

    html = f"""
    <!DOCTYPE html>
    <html lang="es-AR">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Panel de Asistencias - IPET 1308</title>
        <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
        <meta http-equiv="refresh" content="5">
    </head>
    <body class="bg-light">
        <div class="container py-5">
            <div class="d-flex justify-content-between align-items-center mb-4">
                <div>
                    <h1 class="display-5 fw-bold text-primary">🏫 IPET 1308</h1>
                    <p class="lead text-secondary mb-0">Panel de Control en Tiempo Real — {hoy.strftime('%d/%m/%Y')} ({ahora_local.strftime('%H:%M:%S')})</p>
                </div>
                <div>
                    <a href="/logout/" class="btn btn-outline-danger fw-semibold rounded-pill px-4 shadow-sm">🚪 Cerrar Sesión</a>
                </div>
            </div>

            {aviso_dia}

            <div class="row text-center mb-4">
                <div class="col-md-6 mb-3">
                    <div class="card shadow-sm border-0 p-4 bg-white rounded-4">
                        <h2 class="display-4 fw-bold text-dark">{total_alumnos}</h2>
                        <p class="text-muted mb-0 fw-semibold">Alumnos Registrados</p>
                    </div>
                </div>
                <div class="col-md-6 mb-3">
                    <div class="card shadow-sm border-0 p-4 bg-white rounded-4">
                        <h2 class="display-4 fw-bold text-success">{total_presentes}</h2>
                        <p class="text-muted mb-0 fw-semibold">Registros Hoy</p>
                    </div>
                </div>
            </div>

            <div class="card shadow-sm border-0 p-4 bg-white rounded-4 mb-4">
                <h3 class="fw-bold text-secondary mb-3">📋 Últimos Registros de Hoy</h3>
                <div class="table-responsive">
                    <table class="table table-hover align-middle">
                        <thead class="table-dark">
                            <tr>
                                <th>Alumno</th>
                                <th>Código / DNI</th>
                                <th>Estado</th>
                                <th>Horarios</th>
                            </tr>
                        </thead>
                        <tbody>
                            {filas_tabla}
                        </tbody>
                    </table>
                </div>
            </div>

            <div class="row justify-content-center">
                <div class="col-md-6 d-grid gap-3">
                    <a href="/reporte/" class="btn btn-success btn-lg shadow-sm py-3 fw-semibold rounded-3">
                        📊 Ver Reporte Diario Completo
                    </a>
                    <a href="/alumnos/" class="btn btn-primary btn-lg shadow-sm py-3 fw-semibold rounded-3">
                        👥 Gestionar Alumnos
                    </a>
                    <a href="/alumnos/agregar/" class="btn btn-outline-primary btn-lg py-3 fw-semibold rounded-3">
                        ➕ Registrar Nuevo Alumno
                    </a>
                    <a href="/horarios/" class="btn btn-outline-dark btn-lg py-3 fw-semibold rounded-3">
                        🕒 Gestionar Horarios Escolares
                    </a>
                    <a href="/escaner/" class="btn btn-outline-info btn-lg py-3 fw-semibold rounded-3 text-dark">
                        📷 Ir al Escáner QR de Alumnos
                    </a>
                    <a href="/admin-seguro/" class="btn btn-secondary btn-sm mt-2 text-white rounded-3 py-2">
                        ⚙️ Ir al Panel de Administración Técnico (Pide Clave)
                    </a>
                </div>
            </div>
        </div>
    </body>
    </html>
    """
    return HttpResponse(html)


@csrf_exempt
def escaner_view(request):
    mensaje = ""
    tipo_alerta = ""

    if request.method == 'POST':
        codigo = request.POST.get('codigo')
        accion = request.POST.get('accion')

        if codigo and codigo != "Esperando código QR..." and accion:
            codigo = codigo.strip()
            try:
                alumno = Alumno.objects.filter(codigo_identificador__iexact=codigo).first()
                if not alumno:
                    alumno = Alumno.objects.filter(dni__iexact=codigo).first()
                if not alumno:
                    alumno = Alumno.objects.filter(codigo_identificador__icontains=codigo).first()

                if not alumno:
                    raise Alumno.DoesNotExist()

                ahora_local = timezone.localtime(timezone.now())
                hoy = ahora_local.date()
                inicio_hoy, fin_hoy = _rango_dia_local(hoy, ahora_local.tzinfo)
                hora_texto = ahora_local.strftime('%H:%M:%S')
                excepcion_hoy = obtener_excepcion_calendario(hoy)

                if not es_dia_habil_escolar(hoy):
                    motivo = f": {excepcion_hoy.descripcion}" if excepcion_hoy and excepcion_hoy.descripcion else ""
                    mensaje = f"⚠️ Hoy ({hoy.strftime('%d/%m/%Y')}) figura como día NO HÁBIL / sin clases{motivo}."
                    tipo_alerta = "warning"
                elif accion == 'ingreso':
                    asistencia_existente = Asistencia.objects.filter(
                        alumno=alumno,
                        fecha_hora__range=(inicio_hoy, fin_hoy)
                    ).first()
                    if asistencia_existente:
                        hora_ing = timezone.localtime(_obtener_ingreso_dt(asistencia_existente)).strftime('%H:%M:%S')
                        estado_ing = _obtener_estado_ingreso(asistencia_existente)
                        mensaje = (
                            f"⚠️ {alumno.nombre} {alumno.apellido} ya tenía su ingreso registrado hoy "
                            f"a las {hora_ing} ({estado_ing})."
                        )
                        tipo_alerta = "warning"
                    else:
                        estado_calculado, horario_asociado = evaluar_estado_ingreso(ahora_local)
                        Asistencia.objects.create(
                            alumno=alumno,
                            horario=horario_asociado,
                            calendario=excepcion_hoy,
                            fecha_hora=ahora_local,
                            fecha_hora_ingreso=ahora_local,
                            estado_ingreso=estado_calculado,
                            estado=estado_calculado,
                        )
                        detalle_horario = ""
                        if horario_asociado:
                            detalle_horario = (
                                f" | Horario {horario_asociado.dia_semana}: "
                                f"{horario_asociado.hora_entrada.strftime('%H:%M')} "
                                f"(tol. {horario_asociado.tolerancia_minutos}m)"
                            )
                        mensaje = (
                            f"✅ Ingreso registrado para {alumno.nombre} {alumno.apellido} "
                            f"a las {hora_texto} — Estado: {estado_calculado}{detalle_horario}."
                        )
                        tipo_alerta = "success" if estado_calculado == "En buen tiempo" else "warning"
                elif accion == 'retiro':
                    horario_asociado = obtener_horario_para_fecha(hoy)
                    asistencia = Asistencia.objects.filter(
                        alumno=alumno,
                        fecha_hora__range=(inicio_hoy, fin_hoy)
                    ).first()
                    if asistencia:
                        if not asistencia.fecha_hora_ingreso:
                            asistencia.fecha_hora_ingreso = asistencia.fecha_hora
                        if not asistencia.estado_ingreso:
                            asistencia.estado_ingreso = _obtener_estado_ingreso(asistencia)

                        hora_ing = timezone.localtime(_obtener_ingreso_dt(asistencia)).strftime('%H:%M:%S')
                        estado_ing = asistencia.estado_ingreso

                        if asistencia.estado == 'Retirado' and asistencia.fecha_hora_retiro:
                            hora_ret = timezone.localtime(asistencia.fecha_hora_retiro).strftime('%H:%M:%S')
                            mensaje = (
                                f"⚠️ {alumno.nombre} {alumno.apellido} ya figuraba como RETIRADO hoy "
                                f"(Retiro: {hora_ret} | Ingreso: {hora_ing} - {estado_ing})."
                            )
                            tipo_alerta = "warning"
                        else:
                            asistencia.estado = 'Retirado'
                            asistencia.fecha_hora_retiro = ahora_local
                            if horario_asociado and not asistencia.horario:
                                asistencia.horario = horario_asociado
                            if excepcion_hoy and not asistencia.calendario:
                                asistencia.calendario = excepcion_hoy
                            asistencia.save()
                            mensaje = (
                                f"🚪 Retiro registrado para {alumno.nombre} {alumno.apellido} "
                                f"a las {hora_texto} (Ingreso: {hora_ing} — {estado_ing})."
                            )
                            tipo_alerta = "info"
                    else:
                        Asistencia.objects.create(
                            alumno=alumno,
                            horario=horario_asociado,
                            calendario=excepcion_hoy,
                            fecha_hora=ahora_local,
                            fecha_hora_retiro=ahora_local,
                            estado='Retirado',
                        )
                        mensaje = (
                            f"🚪 Retiro registrado para {alumno.nombre} {alumno.apellido} "
                            f"a las {hora_texto} (sin ingreso previo registrado)."
                        )
                        tipo_alerta = "info"
            except Alumno.DoesNotExist:
                mensaje = f"❌ Error: El código o DNI '{codigo}' no fue encontrado en la base de datos."
                tipo_alerta = "danger"
        else:
            if not codigo or codigo == "Esperando código QR...":
                mensaje = "❌ Error: Debes escanear un código QR con la cámara primero."
            elif not accion:
                mensaje = "❌ Error: No se seleccionó ninguna acción."
            tipo_alerta = "danger"

    context = {
        'mensaje': mensaje,
        'tipo_alerta': tipo_alerta,
    }
    return render(request, 'asistencias/escaner.html', context)


@user_passes_test(es_usuario_autorizado, login_url='/login/')
def reporte_diario_view(request):
    ahora_local = timezone.localtime(timezone.now())
    hoy = ahora_local.date()
    fecha_str = request.GET.get('fecha')

    if fecha_str:
        try:
            fecha_filtro = datetime.strptime(fecha_str, '%Y-%m-%d').date()
        except ValueError:
            fecha_filtro = hoy
    else:
        fecha_filtro = hoy

    inicio_dia, fin_dia = _rango_dia_local(fecha_filtro, ahora_local.tzinfo)
    es_habil = es_dia_habil_escolar(fecha_filtro)
    excepcion = obtener_excepcion_calendario(fecha_filtro)
    horario_dia = obtener_horario_para_fecha(fecha_filtro) if es_habil else None

    asistencias_qs = list(
        Asistencia.objects.select_related('alumno', 'horario', 'calendario').filter(
            fecha_hora__range=(inicio_dia, fin_dia)
        ).order_by('-fecha_hora')
    )

    for asis in asistencias_qs:
        aplicar_cierre_automatico_si_corresponde(
            asis,
            horario_fallback=horario_dia,
            momento_referencia=ahora_local,
        )

    filas_reporte = []
    alumnos_con_registro = set()

    for asis in asistencias_qs:
        alumnos_con_registro.add(asis.alumno_id)
        hora_ing = timezone.localtime(_obtener_ingreso_dt(asis)).strftime('%H:%M:%S')
        estado_ing = _obtener_estado_ingreso(asis)
        hora_ret = (
            timezone.localtime(asis.fecha_hora_retiro).strftime('%H:%M:%S')
            if asis.fecha_hora_retiro
            else "--:--:--"
        )
        horario_ref = asis.horario or horario_dia
        filas_reporte.append({
            'alumno': asis.alumno,
            'estado': asis.estado,
            'estado_ingreso': estado_ing,
            'hora_ingreso': hora_ing,
            'hora_retiro': hora_ret,
            'hora_texto': f"Ing: {hora_ing} | Ret: {hora_ret}",
            'horario_texto': (
                f"{horario_ref.hora_entrada.strftime('%H:%M')} - {horario_ref.hora_salida.strftime('%H:%M')}"
                if horario_ref
                else "Sin horario"
            ),
        })

    if es_habil:
        for alumno in Alumno.objects.all().order_by('apellido', 'nombre'):
            if alumno.id not in alumnos_con_registro:
                filas_reporte.append({
                    'alumno': alumno,
                    'estado': 'Ausente',
                    'estado_ingreso': 'Ausente',
                    'hora_ingreso': '--:--:--',
                    'hora_retiro': '--:--:--',
                    'hora_texto': '--:--:--',
                    'horario_texto': (
                        f"{horario_dia.hora_entrada.strftime('%H:%M')} - {horario_dia.hora_salida.strftime('%H:%M')}"
                        if horario_dia
                        else "Sin horario"
                    ),
                })

    total_en_buen_tiempo = sum(1 for f in filas_reporte if f['estado_ingreso'] == 'En buen tiempo' and f['estado'] != 'Ausente')
    total_tarde = sum(1 for f in filas_reporte if f['estado_ingreso'] == 'Tarde' and f['estado'] != 'Ausente')
    total_ausentes = sum(1 for f in filas_reporte if f['estado'] == 'Ausente')
    total_retirados = sum(1 for f in filas_reporte if f['estado'] == 'Retirado')

    mensaje_calendario = ""
    if not es_habil:
        if excepcion and excepcion.descripcion:
            mensaje_calendario = f"Día no hábil ({excepcion.descripcion}). No se computan asistencias ni ausentes."
        else:
            mensaje_calendario = "Día no hábil (fin de semana o sin clases). No se computan asistencias ni ausentes."

    context = {
        'fecha_filtro': fecha_filtro.strftime('%Y-%m-%d'),
        'fecha_filtro_arg': fecha_filtro.strftime('%d/%m/%Y'),
        'es_habil': es_habil,
        'mensaje_calendario': mensaje_calendario,
        'filas_reporte': filas_reporte,
        'asistencias': asistencias_qs,
        'total_asistencias': len(filas_reporte),
        'total_en_buen_tiempo': total_en_buen_tiempo,
        'total_presentes': total_en_buen_tiempo,
        'total_tarde': total_tarde,
        'total_ausentes': total_ausentes,
        'total_retirados': total_retirados,
    }

    return render(request, 'asistencias/reporte_diario.html', context)


@user_passes_test(es_usuario_autorizado, login_url='/login/')
def lista_alumnos_view(request):
    alumnos = Alumno.objects.all().order_by('apellido', 'nombre')
    context = {
        'alumnos': alumnos,
    }
    return render(request, 'asistencias/lista_alumnos.html', context)


@user_passes_test(es_usuario_autorizado, login_url='/login/')
def agregar_alumno_view(request):
    mensaje = ""
    tipo_alerta = ""
    alumno_creado = None

    if request.method == 'POST':
        nombre = request.POST.get('nombre')
        apellido = request.POST.get('apellido')
        dni = request.POST.get('dni')

        if nombre and apellido and dni:
            nombre = nombre.strip()
            apellido = apellido.strip()
            dni = dni.strip().replace('.', '')
            try:
                codigo_generado = f"IPET1308-{dni}"

                alumno_creado = Alumno(
                    nombre=nombre,
                    apellido=apellido,
                    dni=dni,
                    codigo_identificador=codigo_generado,
                )

                img = qrcode.make(codigo_generado)
                buffer = BytesIO()
                img.save(buffer, format="PNG")

                nombre_archivo = f"QR_{codigo_generado}.png"
                alumno_creado.qr_code.save(nombre_archivo, File(buffer), save=True)

                mensaje = f"✅ Alumno {apellido}, {nombre} registrado con éxito y QR generado."
                tipo_alerta = "success"
            except Exception:
                mensaje = f"❌ Error al registrar: Es posible que el DNI '{dni}' ya esté registrado en la base de datos."
                tipo_alerta = "danger"
        else:
            mensaje = "⚠️ Todos los campos son obligatorios."
            tipo_alerta = "warning"

    context = {
        'mensaje': mensaje,
        'tipo_alerta': tipo_alerta,
        'alumno': alumno_creado,
    }
    return render(request, 'asistencias/agregar_alumno.html', context)


@user_passes_test(es_usuario_autorizado, login_url='/login/')
def gestionar_horarios_view(request):
    mensaje = ""
    tipo_alerta = ""

    if request.method == 'POST':
        accion = request.POST.get('accion')

        if accion == 'guardar':
            dia_semana = request.POST.get('dia_semana', '').strip()
            hora_entrada_str = request.POST.get('hora_entrada', '').strip()
            hora_salida_str = request.POST.get('hora_salida', '').strip()
            tolerancia_str = request.POST.get('tolerancia_minutos', '10').strip()
            es_excepcional = request.POST.get('es_excepcional') == 'on'

            dias_validos = {d[0] for d in DIAS_SEMANA}

            if dia_semana not in dias_validos or not hora_entrada_str or not hora_salida_str:
                mensaje = "⚠️ Completá día, hora de entrada y hora de salida."
                tipo_alerta = "warning"
            elif dia_semana in DIAS_EXCEPCIONALES and not es_excepcional:
                mensaje = f"⚠️ Para {dia_semana} tenés que marcar 'Solo para casos excepcionales'."
                tipo_alerta = "warning"
            else:
                try:
                    hora_entrada = datetime.strptime(hora_entrada_str, '%H:%M').time()
                    hora_salida = datetime.strptime(hora_salida_str, '%H:%M').time()
                    tolerancia = max(0, int(tolerancia_str or 10))

                    if hora_salida <= hora_entrada:
                        mensaje = "⚠️ La hora de salida debe ser posterior a la hora de entrada."
                        tipo_alerta = "warning"
                    else:
                        horario, creado = HorarioEscolar.objects.update_or_create(
                            dia_semana=dia_semana,
                            defaults={
                                'hora_entrada': hora_entrada,
                                'hora_salida': hora_salida,
                                'tolerancia_minutos': tolerancia,
                                'es_excepcional': es_excepcional,
                            }
                        )
                        accion_txt = "creado" if creado else "actualizado"
                        mensaje = (
                            f"✅ Horario de {horario.dia_semana} {accion_txt}: "
                            f"{hora_entrada.strftime('%H:%M')} a {hora_salida.strftime('%H:%M')} "
                            f"(Tolerancia: {tolerancia} min)."
                        )
                        tipo_alerta = "success"
                except ValueError:
                    mensaje = "❌ Formato de hora o tolerancia inválido."
                    tipo_alerta = "danger"

        elif accion == 'eliminar':
            horario_id = request.POST.get('horario_id')
            horario = HorarioEscolar.objects.filter(id=horario_id).first()
            if horario:
                nombre_dia = horario.dia_semana
                horario.delete()
                mensaje = f"🗑️ Horario de {nombre_dia} eliminado."
                tipo_alerta = "info"

    orden_dias = {d[0]: idx for idx, d in enumerate(DIAS_SEMANA)}
    horarios = sorted(
        HorarioEscolar.objects.all(),
        key=lambda h: orden_dias.get(h.dia_semana, 99)
    )

    opciones_dia = ""
    for valor, etiqueta in DIAS_SEMANA:
        opciones_dia += f'<option value="{valor}">{etiqueta}</option>'

    filas_horarios = ""
    for h in horarios:
        badge_exc = (
            '<span class="badge bg-warning text-dark">Excepcional</span>'
            if h.es_excepcional
            else '<span class="badge bg-primary">Regular</span>'
        )
        exc_js = "true" if h.es_excepcional else "false"
        filas_horarios += f"""
        <tr>
            <td class="fw-bold">{h.dia_semana}</td>
            <td>{h.hora_entrada.strftime('%H:%M')}</td>
            <td>{h.hora_salida.strftime('%H:%M')}</td>
            <td>{h.tolerancia_minutos} min</td>
            <td>{badge_exc}</td>
            <td class="text-end">
                <button type="button" class="btn btn-sm btn-outline-primary me-1"
                    onclick="cargarHorario('{h.dia_semana}', '{h.hora_entrada.strftime('%H:%M')}', '{h.hora_salida.strftime('%H:%M')}', '{h.tolerancia_minutos}', {exc_js})">
                    ✏️ Editar
                </button>
                <form method="POST" class="d-inline" onsubmit="return confirm('¿Eliminar el horario de {h.dia_semana}?');">
                    <input type="hidden" name="accion" value="eliminar">
                    <input type="hidden" name="horario_id" value="{h.id}">
                    <button type="submit" class="btn btn-sm btn-outline-danger">🗑️ Eliminar</button>
                </form>
            </td>
        </tr>
        """

    if not filas_horarios:
        filas_horarios = "<tr><td colspan='6' class='text-center text-muted py-4'>No hay horarios cargados todavía.</td></tr>"

    alerta_html = (
        f'<div class="alert alert-{tipo_alerta} fw-bold rounded-4 shadow-sm">{mensaje}</div>'
        if mensaje
        else ''
    )

    html = f"""
    <!DOCTYPE html>
    <html lang="es-AR">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Gestionar Horarios - IPET 1308</title>
        <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    </head>
    <body class="bg-light">
        <div class="container py-5">
            <div class="d-flex justify-content-between align-items-center mb-4">
                <div>
                    <h1 class="fw-bold text-primary mb-1">🕒 Horarios Escolares</h1>
                    <p class="text-secondary mb-0">Configurá entrada, salida y tolerancia por día de la semana</p>
                </div>
                <a href="/" class="btn btn-outline-secondary fw-semibold rounded-3">← Volver al Panel</a>
            </div>

            {alerta_html}

            <div class="card shadow-sm border-0 p-4 bg-white rounded-4 mb-4">
                <h4 class="fw-bold text-secondary mb-3" id="titulo-form">➕ Cargar o Actualizar Horario</h4>
                <form method="POST" class="row g-3 align-items-end">
                    <input type="hidden" name="accion" value="guardar">
                    <div class="col-md-3">
                        <label class="form-label fw-bold">Día de la semana:</label>
                        <select name="dia_semana" id="dia_semana" class="form-select" required onchange="ajustarExcepcional()">
                            {opciones_dia}
                        </select>
                    </div>
                    <div class="col-md-2">
                        <label class="form-label fw-bold">Hora entrada:</label>
                        <input type="time" name="hora_entrada" id="hora_entrada" class="form-control" required>
                    </div>
                    <div class="col-md-2">
                        <label class="form-label fw-bold">Hora salida:</label>
                        <input type="time" name="hora_salida" id="hora_salida" class="form-control" required>
                    </div>
                    <div class="col-md-2">
                        <label class="form-label fw-bold">Tolerancia (min):</label>
                        <input type="number" name="tolerancia_minutos" id="tolerancia_minutos" class="form-control" value="10" min="0" max="180" required>
                    </div>
                    <div class="col-md-3">
                        <div class="form-check mb-2">
                            <input class="form-check-input" type="checkbox" name="es_excepcional" id="es_excepcional">
                            <label class="form-check-label fw-semibold" for="es_excepcional">
                                Solo casos excepcionales (Sáb/Dom)
                            </label>
                        </div>
                        <button type="submit" class="btn btn-primary w-100 fw-bold rounded-3">💾 Guardar Horario</button>
                    </div>
                </form>
            </div>

            <div class="card shadow-sm border-0 p-4 bg-white rounded-4">
                <h4 class="fw-bold text-secondary mb-3">📋 Horarios Configurados</h4>
                <div class="table-responsive">
                    <table class="table table-hover align-middle mb-0">
                        <thead class="table-dark">
                            <tr>
                                <th>Día</th>
                                <th>Entrada</th>
                                <th>Salida</th>
                                <th>Tolerancia</th>
                                <th>Tipo</th>
                                <th class="text-end">Acciones</th>
                            </tr>
                        </thead>
                        <tbody>
                            {filas_horarios}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <script>
            function cargarHorario(dia, entrada, salida, tolerancia, excepcional) {{
                document.getElementById('dia_semana').value = dia;
                document.getElementById('hora_entrada').value = entrada;
                document.getElementById('hora_salida').value = salida;
                document.getElementById('tolerancia_minutos').value = tolerancia;
                document.getElementById('es_excepcional').checked = excepcional;
                document.getElementById('titulo-form').innerText = '✏️ Editando horario de ' + dia;
                window.scrollTo({{ top: 0, behavior: 'smooth' }});
            }}

            function ajustarExcepcional() {{
                const dia = document.getElementById('dia_semana').value;
                document.getElementById('es_excepcional').checked = (dia === 'Sábado' || dia === 'Domingo');
            }}
        </script>
    </body>
    </html>
    """
    return HttpResponse(html)


@login_required
def portal_alumno(request):
    return HttpResponse("<h1>Portal del Alumno</h1><p>Vista exclusiva para alumnos.</p>")


@login_required
def admin_seguro_view(request):
    logout(request)
    return redirect('/admin/login/?next=/admin/')