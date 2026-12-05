from dotenv import load_dotenv
load_dotenv()

from fasthtml import ft
from fasthtml.common import fast_app, serve
from starlette.responses import FileResponse, RedirectResponse, Response
from op_tcg.backend.utils.environment import is_debug
from op_tcg.frontend.utils.scripts import create_decklist_deep_link_script
from op_tcg.frontend.components.layout import layout
from op_tcg.frontend.pages.home import home_page, create_filter_components as home_filters
from op_tcg.frontend.pages.leader import leader_page, create_filter_components as leader_filters
from op_tcg.frontend.pages.tournaments import tournaments_page, create_filter_components as tournament_filters
from op_tcg.frontend.pages.card_movement import card_movement_page, create_filter_components as card_movement_filters
from op_tcg.frontend.pages.matchups import matchups_page, create_filter_components as matchups_filters
from op_tcg.frontend.pages.card_popularity import card_popularity_page, create_filter_components as card_popularity_filters
from op_tcg.frontend.pages.prices import prices_page, create_filter_components as prices_filters
from op_tcg.frontend.pages.watchlist import watchlist_page
from op_tcg.frontend.pages.deckbuilder import deckbuilder_page
from op_tcg.frontend.pages.meta import meta_page, create_filter_components as meta_filters
from op_tcg.frontend.pages.settings import settings_content
from op_tcg.frontend.pages.register import register_content
from op_tcg.frontend.utils.csrf import get_csrf_token
from op_tcg.frontend.pages.bug_report import bug_report_page
from op_tcg.frontend.pages.about import about_page
from op_tcg.frontend.pages.privacy import privacy_page
from op_tcg.frontend.api.routes.main import setup_api_routes
from op_tcg.frontend.api.routes.auth import setup_auth_routes
from op_tcg.frontend.api.routes.settings import setup_settings_routes
from op_tcg.backend.models.input import MetaFormat, MetaFormatRegion, SideMetaFormat
from op_tcg.frontend.api.models import SIDE_META_FORMAT_NONE
from op_tcg.backend.models.cards import CardCurrency
from op_tcg.backend.db import get_user_settings
from starlette.requests import Request
from op_tcg.frontend.utils.cache_warmer import (
    start_cache_warming, stop_cache_warming, get_cache_warmer, is_authorized_warm_request,
)
from op_tcg.frontend.utils.seo import canonical_base, write_static_sitemap, page_head
from op_tcg.frontend.utils.og_images import (
    get_meta_og_image_bytes, warm_meta_og_image,
    get_leader_og_image_bytes, warm_leader_og_image,
)
from op_tcg.frontend.utils.middleware import canonical_redirect_middleware
from op_tcg.backend.db import upsert_user_activity
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
import asyncio
import os
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Security: Load secret key from environment
SECRET_KEY = os.environ["SESSION_MIDDLEWARE_SECRET_KEY"]


async def lifespan(app):
    """Application lifespan manager - runs in the same process as request handlers"""
    logger.info("Starting OP TCG Leaderboard application...")
    
    try:
        if not is_debug():
            # Warm up before serving: Cloud Run allocates CPU during container startup, while
            # request-based billing throttles background threads once the instance is idle.
            # On deploys, traffic stays on the old revision until this completes.
            await run_in_threadpool(get_cache_warmer().warm_cache_sync)
            start_cache_warming()
        # Generate static sitemap on startup so /sitemap.xml is always available
        write_static_sitemap()
        logger.info("Static sitemap.xml generated successfully")
        # Pre-generate OG images so social previews are ready immediately
        warm_meta_og_image()
        warm_leader_og_image()
    except Exception as e:
        logger.error(f"Failed to start cache warming: {e}")
    
    yield  # Application runs here
    
    # Cleanup on shutdown
    logger.info("Shutting down OP TCG Leaderboard application...")
    try:
        stop_cache_warming()
        logger.info("Cache warming stopped successfully")
    except Exception as e:
        logger.error(f"Error stopping cache warming: {e}")

# Create main app with lifespan manager
app, rt = fast_app(
    pico=False,
    lifespan=lifespan,
    secret_key=SECRET_KEY,
    hdrs=[
        # Favicon
        ft.Link(rel="icon", type="image/png", href="/public/favicon32x23.png"),
        # Impact site verification
        ft.Meta(name="impact-site-verification", content="42884b40-0e25-4302-9ead-e1bd322b1ed8"),
        ft.Meta(name="impact-site-verification", value="0370b8e5-8f21-4d92-abec-24bb08c33214"),
        # Basic SEO defaults (can be overridden per-route)
        ft.Meta(name="viewport", content="width=device-width, initial-scale=1"),
        ft.Meta(name="theme-color", content="#111827"),
        ft.Meta(property="og:site_name", content="OP TCG Leaderboard"),
        ft.Meta(property="og:type", content="website"),
        ft.Meta(name="twitter:card", content="summary_large_image"),
        ft.Meta(name="twitter:site", content="@op_leaderboard"),
        ft.Style(':root { --pico-font-size: 100%; }'),
        ft.Link(rel="preconnect", href="https://fonts.googleapis.com"),
        ft.Link(rel="preconnect", href="https://fonts.gstatic.com", crossorigin=""),
        ft.Link(rel="stylesheet", href="https://fonts.googleapis.com/css2?family=Bebas+Neue&family=Barlow:wght@300;400;500;600;700&family=Share+Tech+Mono&display=swap"),
        ft.Style('body { background-color: #070b14; } .bg-deep-navy { background-color: #070b14; }'),
        ft.Link(
            href="https://cdn.jsdelivr.net/npm/tailwindcss@2.2.19/dist/tailwind.min.css",
            rel="stylesheet"
        ),
        ft.Link(
            href="/public/css/loading.css",
            rel="stylesheet"
        ),
        ft.Link(
            href="/public/css/multiselect.css",
            rel="stylesheet"
        ),
        ft.Link(
            href="/public/css/double_range_slider.css",
            rel="stylesheet"
        ),
        ft.Link(
            href="/public/css/tooltip.css",
            rel="stylesheet"
        ),
        ft.Link(
            href="/public/css/decklist.css",
            rel="stylesheet"
        ),
        ft.Link(
            href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/css/all.min.css",
            rel="stylesheet"
        ),
        # GoatCounter script
        ft.Script(data_goatcounter="https://op-leaderboard.goatcounter.com/count", src="//gc.zgo.at/count.js"),
        ft.Script(src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"),
        # Core utilities and libraries
        ft.Script(src="/public/js/htmx-loader.js"),  # Conditionally load htmx if not already present
        ft.Script(src="/public/js/utils.js"),
        ft.Script(src="/public/js/charts.js"),
        ft.Script(src="/public/js/multiselect.js"),
        ft.Script(src="/public/js/double_range_slider.js"),
        ft.Script(src="/public/js/sidebar.js"),
        ft.Script(src="/public/js/card-modal.js"),
        ft.Script(src="/public/js/decklist-modal.js"),
        ft.Script(src="/public/js/deckbuilder.js"),
    ],
    #static_path='public'
)

# Setup API routes
setup_api_routes(rt)
setup_auth_routes(rt)
setup_settings_routes(rt)

from starlette.responses import Response as StarletteResponse


class _FileRouteMiddleware(BaseHTTPMiddleware):
    """Serve paths with file extensions before FastHTML routing (which doesn't match dots)."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path == "/sitemap.xml":
            return FileResponse("public/sitemap.xml", media_type="application/xml")
        if path == "/og/meta.png":
            png = get_meta_og_image_bytes()
            if png:
                return StarletteResponse(content=png, media_type="image/png",
                                         headers={"Cache-Control": "public, max-age=14400"})
            return FileResponse("public/favicon32x23.png", media_type="image/png")
        if path == "/og/leader.png":
            png = get_leader_og_image_bytes()
            if png:
                return StarletteResponse(content=png, media_type="image/png",
                                         headers={"Cache-Control": "public, max-age=14400"})
            return FileResponse("public/favicon32x23.png", media_type="image/png")
        return await call_next(request)


app.add_middleware(_FileRouteMiddleware)


@rt("/api/cache/status")
def cache_status():
    """Get cache warmer status"""
    from op_tcg.frontend.utils.cache_warmer import get_cache_warmer
    warmer = get_cache_warmer()
    return {
        "is_running": warmer.is_running,
        "warm_interval_hours": warmer.warm_interval_hours
    }

@rt("/api/cache/stats")
def cache_stats():
    """Get cache performance statistics"""
    from op_tcg.frontend.utils.cache_monitor import get_cache_summary
    return get_cache_summary()


@rt("/api/cache/warm", methods=["post"])
async def warm_cache_manual(request: Request):
    """Run a cache warming cycle, triggered by Cloud Scheduler.

    Cloud Run only allocates CPU while a request is in flight (request-based billing),
    so the cycle runs within the request instead of in the background thread.
    """
    if not is_debug() and not is_authorized_warm_request(
        request.headers.get("authorization"), f"https://{request.headers.get('host')}"
    ):
        return Response(status_code=403)
    try:
        await run_in_threadpool(get_cache_warmer().warm_cache_sync)
        return {"status": "success", "message": "Cache warming completed"}
    except Exception as e:
        logger.error(f"Cache warming request failed: {e}")
        return Response(status_code=500)

@rt("/api/cache/clear")
def clear_cache():
    """Clear all caches"""
    try:
        from op_tcg.frontend.utils.cache import clear_all_caches
        clear_all_caches()
        return {"status": "success", "message": "All caches cleared"}
    except Exception as e:
        return {"status": "error", "message": str(e)}


class _CanonicalHostMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        return await canonical_redirect_middleware(request, call_next)


app.add_middleware(_CanonicalHostMiddleware)


class _ActivityTrackingMiddleware(BaseHTTPMiddleware):
    _SKIP_PREFIXES = ('/api/', '/auth/', '/login', '/logout', '/register', '/og/', '/public/')

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        if (request.method == 'GET'
                and response.status_code == 200
                and not request.headers.get('HX-Request')
                and not any(request.url.path.startswith(p) for p in self._SKIP_PREFIXES)
                and '.' not in request.url.path.rsplit('/', 1)[-1]):
            user = request.session.get('user')
            if user:
                page = request.url.path.strip('/').split('/')[0] or 'home'
                asyncio.create_task(run_in_threadpool(upsert_user_activity, user['sub'], page))

        return response


app.add_middleware(_ActivityTrackingMiddleware)


def _user_setting_defaults(request: Request) -> dict:
    """Return the logged-in user's saved settings, or empty dict if not logged in / no settings."""
    user = request.session.get('user')
    if not user:
        return {}
    try:
        return get_user_settings(user['sub']) or {}
    except Exception:
        return {}


def _region_for_url(region: str | None) -> str | None:
    """Return region only when it is a non-default, non-neutral value worth encoding in a URL."""
    if not region or region == MetaFormatRegion.ALL:
        return None
    return region


@rt("/")
def home(request: Request):
    base = canonical_base(request)
    canonical_url = base
    title = "OP TCG Leaderboard – One Piece TCG Meta, Leaders, Decklists & Prices"
    description = (
        "The #1 source for One Piece TCG competitive data. Live leaderboards, leader win rates, "
        "meta analysis, top decklists, card prices, and matchup stats – updated from official tournament results."
    )
    keywords = (
        "One Piece TCG leaderboard, OP TCG competitive, One Piece card game rankings, "
        "OPTCG tournament results, One Piece TCG win rates, OP TCG meta game, One Piece TCG decklists"
    )
    user_defaults = _user_setting_defaults(request)
    selected_meta_format = request.query_params.get("meta_format")
    selected_region = request.query_params.get("region") or user_defaults.get("region")
    persist_query = {
        "meta_format": selected_meta_format,
        "region": _region_for_url(selected_region),
    }
    selected_meta_format_enum = MetaFormat(selected_meta_format) if selected_meta_format else None
    selected_region_enum = MetaFormatRegion(selected_region) if selected_region else None
    selected_side_meta_format = request.query_params.get("side_meta_format")
    if selected_side_meta_format not in [*SideMetaFormat.to_list(), SIDE_META_FORMAT_NONE]:
        selected_side_meta_format = None
    user = request.session.get('user')
    flash = request.session.pop('flash', None)
    return (
        *page_head(title, description, canonical_url, keywords, base, "One Piece TCG Competitive Leaderboard"),
        layout(
            home_page(side_meta_format=selected_side_meta_format),
            filter_component=home_filters(selected_meta_format=selected_meta_format_enum, selected_region=selected_region_enum),
            current_path="/",
            persist_query=persist_query,
            user=user,
            flash=flash,
        )
    )



@rt("/leader")
def leader_default(request: Request):
    # Get selected meta formats from query params (can be multiple)
    user_defaults = _user_setting_defaults(request)
    selected_meta_format = request.query_params.getlist("meta_format")
    leader_id = request.query_params.get("lid")
    selected_region_str = request.query_params.get("region") or user_defaults.get("region")

    # Convert to MetaFormat enum if present
    if selected_meta_format:
        selected_meta_format = [MetaFormat(mf) for mf in selected_meta_format]

    # Convert to MetaFormatRegion enum if present
    selected_meta_format_region = MetaFormatRegion(selected_region_str) if selected_region_str else None

    base = canonical_base(request)
    canonical_url = f"{base}/leader"
    title = "Leader Meta & Performance – OP TCG Leaderboard"
    description = (
        "Deep-dive into every One Piece TCG leader: meta share, tournament win rates, top decklists, "
        "and head-to-head matchup data across all formats and regions."
    )
    keywords = (
        "One Piece TCG leaders, OP TCG leader tier list, OPTCG leader win rate, "
        "One Piece card game decks, OP TCG best leaders, One Piece TCG decklists by leader"
    )
    og_image_url = f"{base}/og/leader.png"

    persist_query = {
        "meta_format": request.query_params.get("meta_format"),
        "region": _region_for_url(selected_region_str),
    }

    user = request.session.get('user')

    return (
        *page_head(title, description, canonical_url, keywords, base, "One Piece TCG Leader Performance", og_image_url=og_image_url),
        # Shared deep-linking functionality for decklist modals
        create_decklist_deep_link_script(),
        layout(
            leader_page(leader_id, selected_meta_format=selected_meta_format),
            filter_component=leader_filters(
                selected_meta_formats=selected_meta_format,
                selected_leader_id=leader_id,
                selected_region=selected_meta_format_region
            ),
            current_path="/leader",
            persist_query=persist_query,
            user=user
        )
    )

@rt("/tournaments")
def tournaments(request: Request):
    base = canonical_base(request)
    canonical_url = f"{base}/tournaments"
    title = "Tournaments – Results & Decklists – OP TCG Leaderboard"
    description = (
        "Browse One Piece TCG tournament results, final standings, and top decklists from official events "
        "worldwide. Filter by format, region, and placing to find winning strategies."
    )
    keywords = (
        "One Piece TCG tournaments, OPTCG tournament results, One Piece card game event standings, "
        "OP TCG top decklists, One Piece TCG official tournaments, OPTCG regional results"
    )

    # Parse selections (query param > user setting > code default)
    user_defaults = _user_setting_defaults(request)
    selected_meta_formats = request.query_params.getlist("meta_format")
    selected_meta_formats = [MetaFormat(mf) for mf in selected_meta_formats] if selected_meta_formats else None
    selected_region = request.query_params.get("region") or user_defaults.get("region")
    selected_region_enum = MetaFormatRegion(selected_region) if selected_region else None

    persist_query = {
        "meta_format": request.query_params.get("meta_format"),
        "region": _region_for_url(selected_region),
    }

    user = request.session.get('user')

    return (
        *page_head(title, description, canonical_url, keywords, base, "One Piece TCG Tournament Results"),
        # Shared deep-linking functionality for decklist modals
        create_decklist_deep_link_script(),
        layout(tournaments_page(), filter_component=tournament_filters(selected_meta_formats=selected_meta_formats, selected_region=selected_region_enum), current_path="/tournaments", persist_query=persist_query, user=user)
    )

@rt("/card-movement")
def card_movement(request: Request):
    # Get selected meta format and leader ID from query params
    selected_meta_format = request.query_params.get("meta_format")
    selected_leader_id = request.query_params.get("leader_id")

    # Convert to MetaFormat enum if present
    if selected_meta_format:
        selected_meta_format = MetaFormat(selected_meta_format)

    base = canonical_base(request)
    canonical_url = f"{base}/card-movement"
    title = "Card Movement – Prices & Popularity – OP TCG Leaderboard"
    description = (
        "Track One Piece TCG card price trends and tournament popularity shifts between formats. "
        "Spot rising staples, value movers, and cards gaining or losing competitive traction."
    )
    keywords = (
        "One Piece TCG card prices, OP TCG card value, OPTCG price trends, "
        "One Piece card game staples, OP TCG card movement, One Piece TCG market trends"
    )

    user_defaults = _user_setting_defaults(request)
    persist_query = {
        "meta_format": request.query_params.get("meta_format"),
        "region": _region_for_url(request.query_params.get("region") or user_defaults.get("region")),
    }

    user = request.session.get('user')

    return (
        *page_head(title, description, canonical_url, keywords, base, "One Piece TCG Card Price and Popularity Trends"),
        layout(card_movement_page(), filter_component=card_movement_filters(selected_meta_format=selected_meta_format, selected_leader_id=selected_leader_id), current_path="/card-movement", persist_query=persist_query, user=user)
    )

@rt("/matchups")
def matchups(request: Request):
    # Get selected meta formats from query params (can be multiple)
    selected_meta_formats = request.query_params.getlist("meta_format")
    selected_leader_ids = request.query_params.getlist("leader_ids")
    only_official = request.query_params.get("only_official", "true").lower() in ("true", "on", "1", "yes")

    # Convert to MetaFormat enum if present
    if selected_meta_formats:
        selected_meta_formats = [MetaFormat(mf) for mf in selected_meta_formats]

    base = canonical_base(request)
    canonical_url = f"{base}/matchups"
    title = "Leader Matchups – Win Rates & Counters – OP TCG Leaderboard"
    description = (
        "Full One Piece TCG leader vs leader matchup matrix with win rates sourced from official tournament data. "
        "Find the best counters, favourable matchups, and blind spots for every leader."
    )
    keywords = (
        "One Piece TCG matchups, OP TCG leader counters, OPTCG win rate matrix, "
        "One Piece card game matchup data, OP TCG head-to-head, One Piece TCG counter picks"
    )

    user_defaults = _user_setting_defaults(request)
    persist_query = {
        "meta_format": request.query_params.get("meta_format"),
        "region": _region_for_url(request.query_params.get("region") or user_defaults.get("region")),
    }

    user = request.session.get('user')

    return (
        *page_head(title, description, canonical_url, keywords, base, "One Piece TCG Leader Matchup Win Rates"),
        layout(matchups_page(), filter_component=matchups_filters(selected_meta_formats=selected_meta_formats, selected_leader_ids=selected_leader_ids, only_official=only_official), current_path="/matchups", persist_query=persist_query, user=user)
    )

@rt("/meta")
def meta(request: Request):
    base = canonical_base(request)
    canonical_url = f"{base}/meta"
    title = "One Piece TCG Meta Analysis – Leader Win Rates & Tournament Trends | OP TCG Leaderboard"
    description = (
        "Explore One Piece TCG meta game analysis: leader tournament win rates, decklist popularity, "
        "and format trends across all meta formats. Find the strongest leaders and track "
        "how the competitive meta evolves each set."
    )
    keywords = (
        "One Piece TCG meta, OP TCG tier list, One Piece card game leader win rates, "
        "OPTCG tournament meta, One Piece TCG deck popularity, OP TCG meta analysis, "
        "One Piece TCG competitive meta, OPTCG format trends"
    )

    selected_region = request.query_params.get("region")
    selected_region_enum = MetaFormatRegion(selected_region) if selected_region else None
    selected_meta_format = request.query_params.get("meta_format") or MetaFormat.latest_meta_format()

    user_defaults = _user_setting_defaults(request)
    persist_query = {
        "meta_format": str(selected_meta_format),
        "region": _region_for_url(request.query_params.get("region") or user_defaults.get("region")),
    }

    user = request.session.get('user')

    og_image_url = f"{base}/og/meta.png"
    return (
        *page_head(title, description, canonical_url, keywords, base, "One Piece TCG Competitive Meta", og_image_url=og_image_url),
        layout(meta_page(selected_meta_format=str(selected_meta_format)), filter_component=meta_filters(selected_region=selected_region_enum), current_path="/meta", persist_query=persist_query, user=user)
    )


# Card pages
@rt("/card-popularity")
def card_popularity(request: Request):
    base = canonical_base(request)
    canonical_url = f"{base}/card-popularity"
    title = "Card Popularity – Usage & Trends – OP TCG Leaderboard"
    description = (
        "Discover the most-played One Piece TCG cards in competitive tournaments. "
        "See usage rates by leader, format, and region to identify the essential staples and tech choices."
    )
    keywords = (
        "One Piece TCG card usage, OP TCG most played cards, OPTCG card popularity, "
        "One Piece card game staples, OP TCG tech cards, One Piece TCG competitive cards"
    )

    # Parse selections (query param > user setting > code default)
    user_defaults = _user_setting_defaults(request)
    persist_query = {
        "meta_format": request.query_params.get("meta_format"),
        "region": _region_for_url(request.query_params.get("region") or user_defaults.get("region")),
    }
    selected_meta_format = request.query_params.get("meta_format")
    selected_meta_format_enum = MetaFormat(selected_meta_format) if selected_meta_format else None
    selected_currency = request.query_params.get("currency") or user_defaults.get("currency")
    selected_currency_enum = CardCurrency(selected_currency) if selected_currency else None

    user = request.session.get('user')

    return (
        *page_head(title, description, canonical_url, keywords, base, "One Piece TCG Card Usage Statistics"),
        layout(card_popularity_page(), filter_component=card_popularity_filters(selected_meta_format=selected_meta_format_enum, currency=selected_currency_enum), current_path="/card-popularity", persist_query=persist_query, user=user)
    )

# Prices page
@rt("/card-prices")
def prices(request: Request):
    base = canonical_base(request)
    canonical_url = f"{base}/prices"
    title = "Card Prices – Market Trends – OP TCG Leaderboard"
    description = (
        "Current One Piece TCG card prices with historical market trends in EUR and USD. "
        "Track price movements for every card across all sets to time your buys and sells."
    )
    keywords = (
        "One Piece TCG card prices, OP TCG price list, OPTCG market prices, "
        "One Piece card game EUR USD prices, OP TCG card values, One Piece TCG price history"
    )

    user_defaults = _user_setting_defaults(request)
    selected_currency = request.query_params.get("currency") or user_defaults.get("currency")
    selected_currency_enum = CardCurrency(selected_currency) if selected_currency else CardCurrency.EURO
    initial_price_tab = request.query_params.get("price_tab")
    initial_price_tab = initial_price_tab if initial_price_tab in ("cards", "sealed") else "cards"
    selected_artist = request.query_params.get("artist")
    selected_include_alt_art = request.query_params.get("include_alt_art", "").lower() in ("1", "true", "on", "yes")

    user = request.session.get('user')

    return (
        *page_head(title, description, canonical_url, keywords, base, "One Piece TCG Card Prices"),
        layout(prices_page(initial_tab=initial_price_tab), filter_component=prices_filters(selected_currency=selected_currency_enum, selected_artist=selected_artist, selected_include_alt_art=selected_include_alt_art), current_path="/prices", user=user)
    )

# Support pages
@rt("/bug-report")
def bug_report(request: Request):
    base = canonical_base(request)
    canonical_url = f"{base}/bug-report"
    title = "Report a Bug – OP TCG Leaderboard"
    description = "Spotted an issue with OP TCG Leaderboard? Submit a bug report and help us keep the data accurate and the site running smoothly."
    keywords = "OP TCG Leaderboard bug report, One Piece TCG data issue, OPTCG feedback"

    user_defaults = _user_setting_defaults(request)
    persist_query = {
        "meta_format": request.query_params.get("meta_format"),
        "region": _region_for_url(request.query_params.get("region") or user_defaults.get("region")),
    }

    user = request.session.get('user')

    return (
        *page_head(title, description, canonical_url, keywords, base),
        layout(bug_report_page(), filter_component=None, current_path="/bug-report", persist_query=persist_query, user=user)
    )

@rt("/about")
def about(request: Request):
    base = canonical_base(request)
    canonical_url = f"{base}/about"
    title = "About – OP TCG Leaderboard"
    description = (
        "Learn about OP TCG Leaderboard: an independent analytics platform for One Piece TCG "
        "competitive data, crawled from official tournament results and presented free of charge."
    )
    keywords = "about OP TCG Leaderboard, One Piece TCG analytics project, OPTCG data source"

    user_defaults = _user_setting_defaults(request)
    persist_query = {
        "meta_format": request.query_params.get("meta_format"),
        "region": _region_for_url(request.query_params.get("region") or user_defaults.get("region")),
    }

    user = request.session.get('user')

    return (
        *page_head(title, description, canonical_url, keywords, base),
        layout(about_page(), filter_component=None, current_path="/about", persist_query=persist_query, user=user)
    )

@rt("/privacy")
def privacy(request: Request):
    base = canonical_base(request)
    canonical_url = f"{base}/privacy"
    title = "Privacy Policy – OP TCG Leaderboard"
    description = "Privacy policy for OP TCG Leaderboard, covering data collection, Google OAuth, and your rights."
    keywords = "OP TCG Leaderboard privacy policy, One Piece TCG data privacy, OPTCG Google OAuth"

    user = request.session.get('user')

    return (
        *page_head(title, description, canonical_url, keywords, base),
        layout(privacy_page(), filter_component=None, current_path="/privacy", user=user)
    )

@rt("/watchlist")
def watchlist_route(request: Request):
    user = request.session.get('user')
    if not user:
        return RedirectResponse(url="/login?next=/watchlist")

    # Add canonical link to head based on incoming host
    canonical_url = f"{canonical_base(request)}/watchlist"
    title = "My Watchlist – OP TCG Leaderboard"
    description = "View and manage your tracked One Piece TCG cards."

    return (
        ft.Title(title),
        ft.Meta(name="description", content=description),
        ft.Link(rel="canonical", href=canonical_url),
        layout(
            watchlist_page(request),
            current_path="/watchlist",
            user=user
        )
    )

@rt("/deckbuilder")
def deckbuilder_route(request: Request):
    user = request.session.get('user')
    return (
        ft.Title("Deck Builder – OP TCG Leaderboard"),
        ft.Meta(name="description", content="Build and save One Piece TCG decks."),
        layout(
            deckbuilder_page(request),
            current_path="/deckbuilder",
            user=user,
        )
    )


@rt("/register")
def register(request: Request):
    pending = request.session.get('pending_registration')
    if not pending:
        return RedirectResponse(url='/', status_code=302)
    return (
        ft.Title("Create Account – OP TCG Leaderboard"),
        layout(
            register_content(pending_user=pending, csrf_token=get_csrf_token(request.session)),
            current_path="/register",
        )
    )


@rt("/settings")
def settings(request: Request):
    user = request.session.get('user')
    canonical_url = f"{canonical_base(request)}/settings"
    title = "Settings – OP TCG Leaderboard"
    description = "Manage your account settings and preferences."

    return (
        ft.Title(title),
        ft.Meta(name="description", content=description),
        ft.Link(rel="canonical", href=canonical_url),
        layout(
            settings_content(user=user, csrf_token=get_csrf_token(request.session)),
            current_path="/settings",
            user=user
        )
    )


if __name__ == "__main__":
    # Start background tasks
    serve()
