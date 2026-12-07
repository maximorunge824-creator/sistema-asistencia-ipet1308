from datetime import datetime, timedelta
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


DIAS_SEMANA = [
    ('Lunes', 'Lunes'),
    ('Martes', 'Martes'),
    ('Miércoles', 'Miércoles'),
    ('Jueves', 'Jueves'),
    ('Viernes', 'Viernes'),
    ('Sábado', 'Sábado (Excepcional)'),
    ('Domingo', 'Domingo (Excepcional)'),
]

MAPA_WEEKDAY_A_DIA = {
    0: 'Lunes',
    1: 'Martes',
    2: 'Miércoles',
    3: 'Jueves',
    4: 'Viernes',
    5: 'Sábado',
    6: 'Domingo',
}

DIAS_EXCEPCIONALES = {'Sábado', 'Domingo'}


class Alumno(models.Model):
    nombre = models.CharField(max_length=100)
    apellido = models.CharField(max_length=100)
    dni = models.CharField(max_length=20, unique=True)
    codigo_identificador = models.CharField(max_length=100, unique=True, blank=True, null=True)
    qr_code = models.ImageField(upload_to='qr_codes/', blank=True, null=True)

    class Meta:
        verbose_name = "Alumno"
        verbose_name_plural = "Alumnos"

    def __str__(self):
        return f"{self.apellido}, {self.nombre}"


class HorarioEscolar(models.Model):
    dia_semana = models.CharField(max_length=25, choices=DIAS_SEMANA, unique=True)
    hora_entrada = models.TimeField()
    hora_salida = models.TimeField()
    tolerancia_minutos = models.PositiveIntegerField(
        default=10,
        verbose_name="Tolerancia de llegada (minutos)"
    )
    es_excepcional = models.BooleanField(
        default=False,
        verbose_name="Solo para casos excepcionales (Sábados / Domingos)"
    )

    class Meta:
        verbose_name = "Horario escolar"
        verbose_name_plural = "Horarios escolares"

    def clean(self):
        if self.dia_semana in DIAS_EXCEPCIONALES and not self.es_excepcional:
            raise ValidationError({
                'es_excepcional': (
                    f"Los horarios para {self.dia_semana} solo pueden usarse en casos excepcionales. "
                    "Marcá 'Solo para casos excepcionales' para guardar."
                )
            })

    def __str__(self):
        marca_exc = " [Excepcional]" if self.es_excepcional else ""
        return (
            f"{self.dia_semana}{marca_exc}: {self.hora_entrada.strftime('%H:%M')} a "
            f"{self.hora_salida.strftime('%H:%M')} (Tolerancia: {self.tolerancia_minutos} min)"
        )


class CalendarioEscolar(models.Model):
    fecha = models.DateField(unique=True)
    descripcion = models.CharField(max_length=255)
    es_habil = models.BooleanField(
        default=False,
        verbose_name="¿Hay clases?",
        help_text="Marcado = habilita clases; vacío = sin clases."
    )

    class Meta:
        verbose_name = "Calendario escolar"
        verbose_name_plural = "Calendario escolar"

    def __str__(self):
        estado_dia = "Hábil" if self.es_habil else "No hábil (Sin clases)"
        return f"{self.fecha.strftime('%d/%m/%Y')} - {estado_dia}: {self.descripcion}"


class Asistencia(models.Model):
    alumno = models.ForeignKey(Alumno, on_delete=models.CASCADE)
    horario = models.ForeignKey(
        HorarioEscolar,
        on_delete=models.SET_NULL,
        blank=True,
        null=True
    )
    calendario = models.ForeignKey(
        CalendarioEscolar,
        on_delete=models.SET_NULL,
        blank=True,
        null=True
    )
    fecha_hora = models.DateTimeField(default=timezone.now)
    fecha_hora_ingreso = models.DateTimeField(blank=True, null=True)
    estado_ingreso = models.CharField(max_length=50, blank=True, null=True)
    fecha_hora_retiro = models.DateTimeField(blank=True, null=True)
    estado = models.CharField(max_length=50, default='En buen tiempo')

    class Meta:
        verbose_name = "Asistencia"
        verbose_name_plural = "Asistencias"

    def __str__(self):
        ref_dt = self.fecha_hora_ingreso or self.fecha_hora
        hora_local = timezone.localtime(ref_dt)
        return f"{self.alumno} - {hora_local.strftime('%d/%m/%Y %H:%M:%S')} ({self.estado})"


def obtener_excepcion_calendario(fecha):
    return CalendarioEscolar.objects.filter(fecha=fecha).first()


def es_dia_habil_escolar(fecha):
    excepcion = obtener_excepcion_calendario(fecha)
    if excepcion is not None:
        return excepcion.es_habil
    return fecha.weekday() < 5


def obtener_horario_para_fecha(fecha):
    nombre_dia = MAPA_WEEKDAY_A_DIA.get(fecha.weekday())
    if not nombre_dia:
        return None

    horario = HorarioEscolar.objects.filter(dia_semana=nombre_dia).first()
    if not horario:
        return None

    if nombre_dia in DIAS_EXCEPCIONALES:
        excepcion = obtener_excepcion_calendario(fecha)
        if not horario.es_excepcional or not excepcion or not excepcion.es_habil:
            return None

    return horario


def evaluar_estado_ingreso(momento_local):
    momento_local = timezone.localtime(momento_local)
    horario = obtener_horario_para_fecha(momento_local.date())
    if not horario:
        return 'En buen tiempo', None

    dt_entrada = datetime.combine(momento_local.date(), horario.hora_entrada)
    dt_entrada = timezone.make_aware(dt_entrada, momento_local.tzinfo)
    limite_tarde = dt_entrada + timedelta(minutes=horario.tolerancia_minutos)

    if momento_local <= limite_tarde:
        return 'En buen tiempo', horario
    return 'Tarde', horario


def aplicar_cierre_automatico_si_corresponde(asistencia, horario_fallback=None, momento_referencia=None):
    """
    Si el alumno ya ingresó (o tiene registro) y no marcó retiro, pero ya pasó la
    hora_salida del horario correspondiente en esa fecha, registra como hora de
    retiro la hora_salida del horario y marca estado='Retirado', conservando
    fecha_hora_ingreso y estado_ingreso.
    """
    if asistencia.estado == 'Ausente' or asistencia.fecha_hora_retiro is not None:
        return False

    horario = asistencia.horario or horario_fallback
    if not horario:
        return False

    ref_ingreso = asistencia.fecha_hora_ingreso or asistencia.fecha_hora
    if not ref_ingreso:
        return False

    ingreso_local = timezone.localtime(ref_ingreso)
    fecha_clase = ingreso_local.date()

    ahora_local = timezone.localtime(momento_referencia or timezone.now())
    dt_salida = datetime.combine(fecha_clase, horario.hora_salida)
    dt_salida = timezone.make_aware(dt_salida, ahora_local.tzinfo)

    if ahora_local >= dt_salida:
        excepcion_dia = obtener_excepcion_calendario(fecha_clase)
        if not asistencia.fecha_hora_ingreso:
            asistencia.fecha_hora_ingreso = ingreso_local
        if not asistencia.estado_ingreso:
            asistencia.estado_ingreso = (
                'En buen tiempo' if asistencia.estado in ('En buen tiempo', 'Presente', None) else asistencia.estado
            )
        if not asistencia.horario:
            asistencia.horario = horario
        if not asistencia.calendario and excepcion_dia:
            asistencia.calendario = excepcion_dia
        asistencia.fecha_hora_retiro = dt_salida
        asistencia.estado = 'Retirado'
        asistencia.save(update_fields=[
            'fecha_hora_ingreso',
            'estado_ingreso',
            'horario',
            'calendario',
            'fecha_hora_retiro',
            'estado',
        ])
        return True

    return False