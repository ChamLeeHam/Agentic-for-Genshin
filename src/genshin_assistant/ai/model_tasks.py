"""Trusted model-call purposes, independent of timing/usage stage names.

Call sites supply these enum values in Python; model output and tool arguments
cannot choose a task or its transport. Every new call must declare its purpose.
"""
from enum import Enum


class ModelTask(Enum):
    ROUTE_CLASSIFICATION = 'route_classification'
    RAG_QUERY = 'rag_query'
    ENTITY_RESOLUTION = 'entity_resolution'
    EVIDENCE_CHECK = 'evidence_check'
    GAME_SCOPE_CHECK = 'game_scope_check'
    RAG_ANSWER = 'rag_answer'
    RAG_ORGANIZATION = 'rag_organization'
    ANSWER_GENERATION = 'answer_generation'
    CONTENT_ORGANIZATION = 'content_organization'
    LAYOUT_PLANNING = 'layout_planning'


MODEL_ROLES = {
    ModelTask.ROUTE_CLASSIFICATION: 'intent_model',
    ModelTask.CONTENT_ORGANIZATION: 'review_model',
    ModelTask.LAYOUT_PLANNING: 'format_model',
}
STRUCTURED_TASKS = frozenset({
    ModelTask.ROUTE_CLASSIFICATION, ModelTask.RAG_QUERY,
    ModelTask.ENTITY_RESOLUTION, ModelTask.EVIDENCE_CHECK,
    ModelTask.GAME_SCOPE_CHECK, ModelTask.LAYOUT_PLANNING,
})


def completion_settings(configuration, task):
    """Select model, endpoint and output cap solely from the trusted task."""
    if not isinstance(task, ModelTask):
        raise TypeError('Model calls require an explicit ModelTask.')
    settings = dict(configuration)
    role = MODEL_ROLES.get(task)
    if role:
        settings['model'] = configuration.get(role) or configuration['model']
    if task is ModelTask.ROUTE_CLASSIFICATION and configuration['intent_provider'] == 'jev':
        settings.update(base_url=configuration['jev_base_url'],
                        api_key=configuration['jev_api_key'], model=configuration['jev_model'])
    if task in STRUCTURED_TASKS:
        settings['output_tokens'] = min(configuration['output_tokens'], 2048)
    return settings
