from fastapi import APIRouter

from domain import band_switch_routes, intake_routes, kit_routes, tone_routes

router = APIRouter()
for module in (intake_routes, tone_routes, kit_routes, band_switch_routes):
    router.include_router(module.router)
