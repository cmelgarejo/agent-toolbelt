"""TUI message catalog. User requests, report bodies and event IDs are data."""
import os

LANGUAGES = ('en', 'es', 'pt-BR')
# English keys are also the fallback text; keep formatting parameters stable.
MESSAGES = {
    'Stopping…': ('Deteniendo…', 'Interrompendo…'),
    's Pause · x Stop': ('s Pausar · x Detener', 's Pausar · x Interromper'),
    'u Resume · x Stop': ('u Reanudar · x Detener', 'u Retomar · x Interromper'),
    'u Resume saved run': ('u Reanudar desde el estado guardado', 'u Retomar do estado salvo'),
    'Resume or stop paused workers before quitting.': ('Reanudá o detené las tareas pausadas antes de salir.', 'Retome ou interrompa as tarefas pausadas antes de sair.'),

    "Total time": ("Tiempo total", "Tempo total"),
    "Launch log": ("Log de lanzamiento", "Log da execução"),
    "Waiting for an execution result.": ("Esperando el resultado de la ejecución.", "Aguardando o resultado da execução."),
    'Work queue': ('Trabajos', 'Fila de tarefas'),
    'Observed roles': ('Roles observados', 'Papéis observados'),
    'Phase metrics': ('Métricas por fase', 'Métricas por fase'),
    'Recent activity': ('Actividad reciente', 'Atividade recente'),
    'Dashboard': ('Panel', 'Painel'),
    'SOFTWARE FACTORY': ('FÁBRICA DE SOFTWARE', 'FÁBRICA DE SOFTWARE'),
    'ROLE / HARNESS              STATE': ('ROL / ARNÉS                 ESTADO', 'PAPEL / HARNESS              ESTADO'),
    'PHASE          DURATION / REPORTED TOKENS': ('FASE           DURACIÓN / TOKENS REPORTADOS', 'FASE           DURAÇÃO / TOKENS INFORMADOS'),
    'No observed executions yet.': ('Todavía no hay ejecuciones observadas.', 'Nenhuma execução observada ainda.'),
    'Running = recorded start; liveness unknown.': ('Inicio registrado; actividad del proceso desconocida.', 'Início registrado; atividade do processo desconhecida.'),
    'Metrics appear after a harness reports them.': ('Las métricas aparecen cuando el arnés las reporta.', 'As métricas aparecem quando o harness as informa.'),
    'No activity recorded. Start a workflow in another terminal.': ('Sin actividad. Presioná n para crear una tarea.', 'Sem atividade. Pressione n para criar uma tarefa.'),
    'unavailable': ('no disponible', 'indisponível'),
    'Unknown': ('Desconocido', 'Desconhecido'),
    'Unknown role': ('Rol desconocido', 'Papel desconhecido'),
    'unknown harness': ('arnés desconocido', 'harness desconhecido'),
    'all': ('todos', 'todos'),
    'plan': ('planificación', 'planejamento'), 'design': ('diseño', 'design'),
    'implement': ('desarrollo', 'implementação'), 'test': ('pruebas', 'testes'),
    'review': ('revisión', 'revisão'), 'document': ('documentación', 'documentação'),
    'explore': ('exploración', 'exploração'), 'verify': ('verificación', 'verificação'),
    'quality': ('calidad', 'qualidade'), 'prompt': ('consulta', 'consulta'),
    'completed': ('completado', 'concluído'), 'done': ('finalizado', 'finalizado'),
    'abandoned': ('abandonado', 'abandonado'), 'accepted': ('aceptado', 'aceito'),
    'running': ('en curso', 'em andamento'), 'unknown': ('desconocido', 'desconhecido'),
    'finished': ('finalizado', 'finalizado'), 'failed': ('falló', 'falhou'),
    'rejected': ('rechazado', 'rejeitado'), 'interrupted': ('interrumpido', 'interrompido'),
    'Planner': ('Planificador', 'Planejador'), 'Designer': ('Diseñador', 'Designer'),
    'Developer': ('Desarrollador', 'Desenvolvedor'), 'Reviewer': ('Revisor', 'Revisor'),
    'Technical writer': ('Documentador', 'Documentador'), 'Researcher': ('Investigador', 'Pesquisador'),
    'Assistant': ('Asistente', 'Assistente'), 'QA': ('QA', 'QA'),
    'Toolbelt / Runs': ('Toolbelt / Trabajos', 'Toolbelt / Tarefas'),
    'Toolbelt / Report': ('Toolbelt / Reporte', 'Toolbelt / Relatório'),
    'Toolbelt / Execution': ('Toolbelt / Ejecución', 'Toolbelt / Execução'),
    'Toolbelt / Run activity': ('Toolbelt / Actividad', 'Toolbelt / Atividade'),
    'No execution metadata available · Esc Activity': ('Sin datos de ejecución · Esc Actividad', 'Sem dados de execução · Esc Atividade'),
    'Resize terminal  ·  q Quit': ('Ampliá la terminal · q Salir', 'Amplie o terminal · q Sair'),
    'No runs match. Press f to clear the role filter.': ('Sin coincidencias. Presioná f para cambiar el filtro.', 'Sem resultados. Pressione f para alterar o filtro.'),
    'No run selected': ('Ningún trabajo seleccionado', 'Nenhuma tarefa selecionada'),
    'All projects': ('Todos los proyectos', 'Todos os projetos'),
    'Focus': ('Foco', 'Foco'), 'Observed start': ('Inicio observado', 'Início observado'),
    'Waiting for execution': ('Esperando ejecución', 'Aguardando execução'),
    'Lines {start}–{end} of {total}': ('Líneas {start}–{end} de {total}', 'Linhas {start}–{end} de {total}'),
    'Run {index} of {total}  ·  {id}': ('Trabajo {index} de {total}  ·  {id}', 'Tarefa {index} de {total}  ·  {id}'),
    'Auto {seconds}s · theme {theme} · role {role} · {language}': ('Auto {seconds}s · tema {theme} · rol {role} · {language}', 'Auto {seconds}s · tema {theme} · papel {role} · {language}'),
    '↑/↓ Work · Enter Details · p Report · f Role · t Theme · l Language · n New · c Config · e Log · q Quit': ('↑/↓ Trabajo · Enter Detalles · p Reporte · f Rol · t Tema · l Idioma · n Nueva · c Config · e Log · q Salir', '↑/↓ Tarefa · Enter Detalhes · p Relatório · f Papel · t Tema · l Idioma · n Nova · c Config · e Log · q Sair'),
    '↑/↓ Scroll  ·  Esc Back  ·  t Theme  ·  r Refresh  ·  q Quit': ('↑/↓ Desplazar · Esc Volver · t Tema · r Actualizar · q Salir', '↑/↓ Rolar · Esc Voltar · t Tema · r Atualizar · q Sair'),
    '↑/↓ Scroll  ·  ←/→ Execution  ·  Esc Activity  ·  q Quit': ('↑/↓ Desplazar · ←/→ Ejecución · Esc Actividad · q Salir', '↑/↓ Rolar · ←/→ Execução · Esc Atividade · q Sair'),
    '↑/↓ Scroll  ·  Enter Execution  ·  p Report  ·  f Role filter  ·  r Refresh  ·  Esc Back  ·  q Quit': ('↑/↓ Desplazar · Enter Ejecución · p Reporte · f Rol · r Actualizar · Esc Volver · q Salir', '↑/↓ Rolar · Enter Execução · p Relatório · f Papel · r Atualizar · Esc Voltar · q Sair'),
    '↑/↓ Move  ·  Enter Report/Details  ·  p Report  ·  f Role filter  ·  t Theme  ·  r Refresh  ·  q Quit': ('↑/↓ Mover · Enter Detalles · p Reporte · f Rol · t Tema · l Idioma · n Nueva · c Config · e Log · q Salir', '↑/↓ Mover · Enter Detalhes · p Relatório · f Papel · t Tema · l Idioma · n Nova · c Config · e Log · q Sair'),
    'Repository (current TUI scope)': ('Repositorio (ámbito actual del TUI)', 'Repositório (escopo atual do TUI)'),
    'New task': ('Nueva tarea', 'Nova tarefa'), 'Repository': ('Repositorio', 'Repositório'),
    'Request': ('Pedido', 'Solicitação'), 'Workflow': ('Workflow', 'Workflow'),
    'Test command (blank: project default)': ('Pruebas (vacío: configuración del proyecto)', 'Testes (vazio: configuração do projeto)'),
    'Isolated worktree from committed HEAD; HIL off.': ('Worktree aislado desde HEAD confirmado; HIL apagado.', 'Worktree isolado a partir do HEAD commitado; HIL desativado.'),
    'Start task': ('Iniciar tarea', 'Iniciar tarefa'),
    'Tab/↑/↓ Field · Enter Next/Start · Esc Cancel': ('Tab/↑/↓ Campo · Enter Siguiente/Iniciar · Esc Cancelar', 'Tab/↑/↓ Campo · Enter Próximo/Iniciar · Esc Cancelar'),
    'Repository and request are required.': ('Repositorio y pedido son obligatorios.', 'Repositório e solicitação são obrigatórios.'),
    'Task launched. Log: {path}': ('Tarea iniciada. Log: {path}', 'Tarefa iniciada. Log: {path}'),
    'Task exited ({code}). Log: {path}': ('La tarea terminó ({code}). Log: {path}', 'A tarefa terminou ({code}). Log: {path}'),
    'Cannot launch: {error}': ('No se pudo iniciar: {error}', 'Não foi possível iniciar: {error}'),
    'New task unavailable in this view.': ('Nueva tarea no disponible en esta vista.', 'Nova tarefa indisponível nesta tela.'),
    'attempt_started': ('ejecución iniciada', 'execução iniciada'),
    'attempt_finished': ('ejecución finalizada', 'execução finalizada'),
    'handoff': ('entrega', 'entrega'), 'checked': ('prueba ejecutada', 'teste executado'),
    'phase_finished': ('fase finalizada', 'fase finalizada'), 'started': ('trabajo creado', 'tarefa criada'),
    'status': ('estado', 'estado'), 'liveness': ('actividad', 'atividade'),
    'parent': ('padre', 'pai'), 'metrics': ('métricas', 'métricas'),
    'started event': ('evento inicial', 'evento inicial'), 'finished event': ('evento final', 'evento final'),
    'reported metrics': ('métricas reportadas', 'métricas informadas'),
    'role': ('rol', 'papel'),
    'Repository must be an initialized Git checkout with a committed HEAD.': ('El repositorio debe tener Git inicializado y un commit.', 'O repositório deve ter Git inicializado e um commit.'),
    'approval_requested': ('aprobación solicitada', 'aprovação solicitada'), 'approval_granted': ('aprobación otorgada', 'aprovação concedida'),
    'interrupted': ('interrumpido', 'interrompido'), 'verified': ('verificado', 'verificado'),
    'Harness (blank: project configuration)': ('Arnés (vacío: configuración del proyecto)', 'Harness (vazio: configuração do projeto)'),
    'ATB configuration': ('Configuración de ATB', 'Configuração do ATB'),
    'New skill: NAME=SOURCE': ('Nuevo skill: NOMBRE=FUENTE', 'Novo skill: NOME=FONTE'),
    'Save configuration': ('Guardar configuración', 'Salvar configuração'),
    'Blank keeps checks/harnesses; blank phase skills clears.': ('Vacío conserva checks/arneses; limpia skills de fase.', 'Vazio mantém checks/harnesses; limpa skills da fase.'),
    'Tab Field · Ctrl+U Clear · Space Options · F2 Save · Esc Cancel': ('Tab Campo · Ctrl+U Limpiar · Espacio Opciones · F2 Guardar · Esc Cancelar', 'Tab Campo · Ctrl+U Limpar · Espaço Opções · F2 Salvar · Esc Cancelar'),
    'Configuration saved: {path}': ('Configuración guardada: {path}', 'Configuração salva: {path}'),
    'PHASE          TIME / TOKENS': ('FASE           TIEMPO / TOKENS', 'FASE           TEMPO / TOKENS'),
    'Resize terminal · Esc Cancel': ('Ampliá la terminal · Esc Cancelar', 'Amplie o terminal · Esc Cancelar'),
    'Space: harness · Ctrl+U: clear field': ('Espacio: arnés · Ctrl+U: limpiar campo', 'Espaço: harness · Ctrl+U: limpar campo'),
    'Isolated HEAD + current atb.toml; HIL off.': ('HEAD aislado + atb.toml actual; HIL apagado.', 'HEAD isolado + atb.toml atual; HIL desativado.'),
    'Pending': ('Pendiente', 'Pendente'),
    'Visible': ('Visibles', 'Visíveis'),
    'In progress': ('En curso', 'Em andamento'),
    'Finished': ('Finalizadas', 'Finalizadas'),
    'Archived': ('Archivadas', 'Arquivadas'),
    'Trash': ('Papelera', 'Lixeira'),
    'Archive': ('Archivar', 'Arquivar'),
    'Restore': ('Restaurar', 'Restaurar'),
    'Move to trash': ('Mover a papelera', 'Mover para a lixeira'),
    'Search': ('Buscar', 'Buscar'),
    'Actions': ('Acciones', 'Ações'),
    'Enter Apply · Esc Cancel': ('Enter Aplicar · Esc Cancelar', 'Enter Aplicar · Esc Cancelar'),
    'Enter Run · Esc Cancel': ('Enter Ejecutar · Esc Cancelar', 'Enter Executar · Esc Cancelar'),
    'Move to trash? y confirm · Esc cancel': ('¿Mover a papelera? y confirma · Esc cancela', 'Mover para a lixeira? y confirma · Esc cancela'),
    'Moved to trash': ('Movido a papelera', 'Movido para a lixeira'),
    'No actions available for this run.': ('Sin acciones para este trabajo.', 'Sem ações para esta tarefa.'),
    '↑/↓ Work · Enter Details · p Report · v View · / Search · m Menu · f Role · n New · q Quit': (
        '↑/↓ Trabajo · Enter Detalles · p Reporte · v Vista · / Buscar · m Menú · f Rol · n Nueva · q Salir',
        '↑/↓ Tarefa · Enter Detalhes · p Relatório · v Vista · / Buscar · m Menu · f Papel · n Nova · q Sair'),
    '↑/↓ Work · Enter Details · p Report · v View · / Search · m Menu · f Role · n New · w Web · q Quit': (
        '↑/↓ Trabajo · Enter Detalles · p Reporte · v Vista · / Buscar · m Menú · f Rol · n Nueva · w Web · q Salir',
        '↑/↓ Tarefa · Enter Detalhes · p Relatório · v Vista · / Buscar · m Menu · f Papel · n Nova · w Web · q Sair'),
    'Auto {seconds}s · theme {theme} · view {view} · role {role} · {language}': (
        'Auto {seconds}s · tema {theme} · vista {view} · rol {role} · {language}',
        'Auto {seconds}s · tema {theme} · vista {view} · papel {role} · {language}'),
    'visibility_changed': ('visibilidad cambiada', 'visibilidade alterada'),
    'Web serve': ('Web serve', 'Web serve'),
    'Web serve unavailable in this view.': (
        'Web serve no disponible en esta vista.',
        'Web serve indisponível nesta tela.'),
    'Cannot start web serve: {error}': (
        'No se pudo iniciar web serve: {error}',
        'Não foi possível iniciar o web serve: {error}'),
    'Web serve started on port {port}.': (
        'Web serve iniciado en el puerto {port}.',
        'Web serve iniciado na porta {port}.'),
    'Web serve stopped.': ('Web serve detenido.', 'Web serve interrompido.'),
    'Stop web serve? y confirm · Esc cancel': (
        '¿Detener web serve? y confirma · Esc cancela',
        'Interromper web serve? y confirma · Esc cancela'),
    'w Stop · Esc Close panel · select lines to copy': (
        'w Detener · Esc Cerrar panel · seleccioná líneas para copiar',
        'w Interromper · Esc Fechar painel · selecione linhas para copiar'),
}


def resolve_language(value=None):
    if value is None or value == 'auto':
        value = next((os.environ[k] for k in ('LC_ALL', 'LC_MESSAGES', 'LANG') if os.environ.get(k)), 'en')
        value = value.split('.')[0].replace('_', '-').lower()
        return 'pt-BR' if value.startswith('pt') else 'es' if value.startswith('es') else 'en'
    if value not in LANGUAGES:
        raise ValueError('TUI language must be en, es, pt-BR or auto')
    return value


def tr(message, locale='en', **values):
    translations = MESSAGES.get(message)
    text = translations[0 if locale == 'es' else 1] if translations and locale != 'en' else message
    return text.format(**values) if values else text


def local_number(value, language='en'):
    if value is None:
        return tr('unavailable', language)
    text = f'{value:,.0f}'
    return text if language == 'en' else text.replace(',', '.')
