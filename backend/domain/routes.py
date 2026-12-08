"""Assemble serving, catalog, observation, and offline sample contracts."""

from fastapi import APIRouter

from domain import catalog_routes, feedback, policies, sample_routes, search_routes

router = APIRouter()
for feature in (catalog_routes.router, policies.router, search_routes.router, feedback.router, sample_routes.router):
    router.include_router(feature)
