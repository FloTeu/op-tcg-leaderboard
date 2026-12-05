import json
import html
from fasthtml import ft
from starlette.requests import Request
from op_tcg.backend.models.input import MetaFormat, MetaFormatRegion
from op_tcg.backend.models.cards import OPTcgCardCatagory, CardCurrency
from op_tcg.frontend.utils.colors import ChartColors
from op_tcg.frontend.utils.extract import (
    get_leader_extended,
    get_card_id_card_data_lookup,
    get_tournament_decklist_data,
    get_card_price_development_data,
    get_sealed_product_price_history,
    get_cardnexus_sealed_price_history,
)
from op_tcg.frontend.utils.charts import create_line_chart, create_leader_win_rate_radar_chart, create_card_occurrence_streaming_chart, create_price_development_chart, create_sealed_price_development_chart
from op_tcg.frontend.utils.win_rate import get_radar_chart_data
from op_tcg.frontend.utils.leader_data import lid_to_name_and_lid



def setup_api_routes(rt):

    @rt("/api/leader-chart/{leader_id}", methods=["GET", "POST"])
    async def leader_line_chart(request: Request, leader_id: str):
        # Check if this is a POST request with chart data
        if request.method == "POST":
            try:
                # Try to get chart data from the request body
                body = await request.body()
                if body:
                    form_data = await request.form()
                    chart_data_str = form_data.get("chart_data")
                    if chart_data_str:
                        # Unescape HTML entities and parse the provided chart data
                        chart_data_unescaped = html.unescape(chart_data_str)
                        chart_data = json.loads(chart_data_unescaped)
                        
                        # Determine chart color based on win rate trend
                        win_rate_values = [d["winRate"] for d in chart_data if d["winRate"] is not None]
                        color = ChartColors.POSITIVE if len(win_rate_values) < 2 or (len(win_rate_values) >= 2 and win_rate_values[-1] > win_rate_values[-2]) else ChartColors.NEGATIVE
                        
                        # Create and return the chart using provided data
                        return create_line_chart(
                            container_id=f"win-rate-chart-{leader_id}",
                            data=chart_data,
                            color=color,
                            show_x_axis=False,
                            show_y_axis=False
                        )
            except (json.JSONDecodeError, KeyError, TypeError):
                # If parsing fails, fall through to the original logic
                pass
        
        # Original logic - fetch data from database
        # Get query parameters
        all_meta_formats = MetaFormat.to_list(region=MetaFormatRegion.ASIA)
        meta_format_list = request.query_params.getlist("meta_format")
        meta_format = MetaFormat(meta_format_list[0] if meta_format_list else MetaFormat.latest_meta_format())
        meta_format_index = all_meta_formats.index(meta_format)
        
        # Get the last_n parameter (default to 5)
        try:
            last_n = int(request.query_params.get("last_n", "5"))
        except ValueError:
            last_n = 5
        
        # Get color parameter (default to neutral for leader page)
        color_param = request.query_params.get("color", None)
        
        # Get only_official parameter 
        only_official_param = request.query_params.get("only_official", "true").lower() in ("true", "on", "1", "yes")
        
        # Get leader data for ALL meta formats up to the selected meta format
        # We need all historical data to build the chart, not just the exact meta format
        region_param = request.query_params.get("region", MetaFormatRegion.ALL.value)
        region = MetaFormatRegion(region_param) if region_param else MetaFormatRegion.ALL
        
        all_leader_data = get_leader_extended(meta_format_region=region)
        
        # Filter by all meta formats up to and including the selected one
        relevant_meta_formats = all_meta_formats[:meta_format_index + 1]
        filtered_leaders = [l for l in all_leader_data if l.meta_format in relevant_meta_formats]
        
        # Apply only_official filter
        filtered_leaders = [l for l in filtered_leaders if l.only_official == only_official_param]
        
        # Sort by meta format to ensure chronological order
        filtered_leaders.sort(key=lambda x: all_meta_formats.index(x.meta_format))

        # Get only the data for the specific leader we're charting
        leader_history = [l for l in filtered_leaders if l.id == leader_id]
        
        if not leader_history:
            # No data for this leader, return empty chart
            return create_line_chart(
                container_id=f"win-rate-chart-{leader_id}",
                data=[],
                color=ChartColors.NEUTRAL,
                show_x_axis=True,
                show_y_axis=True
            )
        
        # Find the range of meta formats where this leader has data
        leader_meta_formats = [l.meta_format for l in leader_history]
        first_leader_meta = min(leader_meta_formats)
        last_leader_meta = max(leader_meta_formats)
        
        # Get the index range for the leader's data
        first_leader_index = all_meta_formats.index(first_leader_meta)
        last_leader_index = all_meta_formats.index(last_leader_meta)
        
        # Create the full range of meta formats to consider (from first leader data to selected meta format)
        full_range_end = max(last_leader_index, meta_format_index) + 1
        meta_formats_range = all_meta_formats[first_leader_index:full_range_end]
        
        # Apply last_n limit - take the last N meta formats from the range
        if len(meta_formats_range) > last_n:
            meta_formats_range = meta_formats_range[-last_n:]
        
        # Create a lookup for existing data points
        meta_to_leader = {l.meta_format: l for l in leader_history}
        
        # Prepare data for the chart, including null values for missing meta formats
        chart_data = []
        for meta_format in meta_formats_range:
            if meta_format in meta_to_leader:
                leader = meta_to_leader[meta_format]
                chart_data.append({
                    "meta": str(meta_format),
                    "winRate": round(leader.win_rate * 100, 2) if leader.win_rate is not None else None,
                    "elo": leader.elo,
                    "matches": leader.total_matches
                })
            else:
                chart_data.append({
                    "meta": str(meta_format),
                    "winRate": None,
                    "elo": None,
                    "matches": None
                })
        
        # Determine chart color based on parameter or trend
        if color_param == "neutral":
            color = ChartColors.NEUTRAL
        else:
            # Default behavior: determine color based on win rate trend
            win_rate_values = [d["winRate"] for d in chart_data if d["winRate"] is not None]
            color = ChartColors.POSITIVE if len(win_rate_values) < 2 or (len(win_rate_values) >= 2 and win_rate_values[-1] > win_rate_values[-2]) else ChartColors.NEGATIVE

        # Create and return the chart
        return create_line_chart(
            container_id=f"win-rate-chart-{leader_id}",
            data=chart_data,
            color=color,
            show_x_axis=True,
            show_y_axis=True
        )


    @rt("/api/leader-radar-chart")
    def leader_radar_chart(request: Request):
        # Get the main leader ID and optional best/worst matchup IDs
        leader_id = request.query_params.get("lid")
        best_matchup_id = request.query_params.get("lid_best")
        worst_matchup_id = request.query_params.get("lid_worst")
        
        # Collect all leader IDs to display
        leader_ids = [leader_id]
        if best_matchup_id:
            leader_ids.append(best_matchup_id)
        if worst_matchup_id:
            leader_ids.append(worst_matchup_id)
        
        # Get meta formats from request
        meta_formats = request.query_params.getlist("meta_format")
        if not meta_formats:
            meta_formats = [MetaFormat.latest_meta_format()]
        else:
            # Convert string values to MetaFormat enum
            meta_formats = [MetaFormat(mf) for mf in meta_formats]
            
        only_official = request.query_params.get("only_official", "true").lower() == "true"
        
        if not leader_id:
            return ft.Div(ft.P("No leader selected", cls="text-red-400"))
        
        # Get leader data to determine colors
        leader_data = get_leader_extended(leader_ids=leader_ids)
        if not leader_data:
            return ft.Div(ft.P("Leader data not found", cls="text-red-400"))
            
        # Get filtered leader data and their colors
        leaders = []
        colors = []
        for lid in leader_ids:
            leader = next((l for l in leader_data if l.id == lid and l.meta_format in meta_formats), None)
            if leader:
                leaders.append(leader)
                colors.append(leader.to_hex_color())
        
        if not leaders:
            return ft.Div(ft.P("Leader match data not found in selected meta format", cls="text-red-400"))
        
        # Get radar chart data
        radar_data = get_radar_chart_data(leader_ids, meta_formats, only_official)
        if not radar_data:
            return ft.Div(ft.P("No matchup data available", cls="text-gray-400"))
        
        # Create a unique ID for this chart instance to avoid conflicts
        chart_id = f"radar-chart-{'-'.join(leader_ids)}-{hash(str(meta_formats))}"
        
        # Create radar chart
        return create_leader_win_rate_radar_chart(
            container_id=chart_id,
            data=radar_data,
            leader_ids=leader_ids,
            colors=colors,
            show_legend=True,
        )

    @rt("/api/card-occurrence-chart")
    def get_card_occurrence_chart(request: Request):
        """Return the card occurrence streaming chart data."""
        card_id = request.query_params.get("card_id")
        meta_format = request.query_params.get("meta_format")
        normalized = request.query_params.get("normalized", "false").lower() == "true"
        
        if not card_id:
            return ft.Div("No card ID provided", cls="text-red-400")
            
        if not meta_format:
            return ft.Div("No meta format provided", cls="text-red-400")
            
        try:
            # Get card data to determine colors and release meta
            card_data_lookup = get_card_id_card_data_lookup()
            card_data = card_data_lookup.get(card_id)
            if not card_data:
                return ft.Div("Card not found", cls="text-red-400")
            
            # Get release meta and subsequent metas (last 10)
            release_meta = card_data.meta_format
            start_meta = release_meta if release_meta != MetaFormat.OP01 else MetaFormat.OP02
            all_meta_formats = MetaFormat.to_list(region=MetaFormatRegion.ASIA)
            meta_formats = all_meta_formats[all_meta_formats.index(start_meta):]
            meta_formats = meta_formats[-10:]  # Last 10 meta formats
            
            # Get leaders of the same color
            leaders_of_same_color = {
                cid: cdata for cid, cdata in card_data_lookup.items() 
                if (cdata.card_category == OPTcgCardCatagory.LEADER and 
                    any(c in cdata.colors for c in card_data.colors))
            }
            
            # Get tournament decklist data
            decklist_data = get_tournament_decklist_data(
                meta_formats, 
                leader_ids=list(leaders_of_same_color.keys())
            )
            
            # Initialize occurrence count dictionary
            init_lid2card_occ_dict = {lid: 0 for lid in leaders_of_same_color.keys()}
            meta_leader_id2card_occurrence_count = {
                mf: init_lid2card_occ_dict.copy() for mf in meta_formats
            }
            
            # Count card occurrences by meta format and leader
            for ddata in decklist_data:
                if (ddata.meta_format in meta_leader_id2card_occurrence_count and 
                    card_id in ddata.decklist):
                    meta_leader_id2card_occurrence_count[ddata.meta_format][ddata.leader_id] += 1
            
            # Get top N leaders by occurrence across last 3 meta formats
            top_n_leaders = 5
            leader_id_to_highest_value = {}
            last_3_metas = meta_formats[-3:] if len(meta_formats) >= 3 else meta_formats
            
            for meta in last_3_metas:
                for lid, occurrence in meta_leader_id2card_occurrence_count[meta].items():
                    if lid not in leader_id_to_highest_value:
                        leader_id_to_highest_value[lid] = occurrence
                    elif leader_id_to_highest_value[lid] < occurrence:
                        leader_id_to_highest_value[lid] = occurrence
            
            most_occurring_leader_ids = [
                k for k, v in sorted(
                    leader_id_to_highest_value.items(), 
                    key=lambda item: item[1], 
                    reverse=True
                )
            ][:top_n_leaders]
            
            # Prepare chart data - only include leaders with occurrences > 0
            chart_data = []
            for meta in meta_formats:
                meta_data = {}
                for lid in most_occurring_leader_ids:
                    occ_count = meta_leader_id2card_occurrence_count[meta][lid]
                    if occ_count > 0:  # Only include leaders with occurrences
                        leader_name = lid_to_name_and_lid(lid)
                        meta_data[leader_name] = occ_count
                chart_data.append(meta_data)
            
            # Get all unique leader names from the filtered data
            all_leader_names = set()
            for meta_data in chart_data:
                all_leader_names.update(meta_data.keys())
            
            if not all_leader_names:
                return ft.Div("No leader data available for this card.", cls="text-gray-400 text-center py-8")
            
            # Calculate total occurrences for each leader in last 2 meta formats for ordering
            last_two_meta_indices = max(0, len(chart_data) - 2)
            leader_occurrences = {}
            
            for leader_name in all_leader_names:
                total_occurrences = 0
                for i in range(last_two_meta_indices, len(chart_data)):
                    total_occurrences += chart_data[i].get(leader_name, 0)
                leader_occurrences[leader_name] = total_occurrences
            
            # Sort by total occurrences (descending) and take top 5
            top_leaders = sorted(leader_occurrences.items(), key=lambda x: x[1], reverse=True)[:5]
            filtered_leader_names = [leader for leader, _ in top_leaders]
            
            # For normalized stacking, reverse order so top leader appears at top visually
            if normalized:
                filtered_leader_names = filtered_leader_names[::-1]
            
            # Filter chart data to only include the top leaders in the correct order
            filtered_chart_data = []
            for meta_data in chart_data:
                filtered_meta = {}
                for leader in filtered_leader_names:
                    filtered_meta[leader] = meta_data.get(leader, 0)
                filtered_chart_data.append(filtered_meta)
            
            # Create the streaming chart
            return create_card_occurrence_streaming_chart(
                container_id=f"card-occurrence-chart-{card_id}",
                data=filtered_chart_data,
                meta_formats=[str(mf) for mf in meta_formats],
                card_name=card_data.name,
                normalized=normalized
            )
            
        except Exception as e:
            return ft.Div(f"Error loading chart: {str(e)}", cls="text-red-400")

    @rt("/api/card-price-development-chart")
    def get_card_price_development_chart(request: Request):
        """Return the card price development chart data."""
        card_id = request.query_params.get("card_id")
        days = request.query_params.get("days", "90")
        include_alt_art = request.query_params.get("include_alt_art", "false").lower() == "true"
        aa_version_param = request.query_params.get("aa_version")
        compact = request.query_params.get("compact", "false").lower() == "true"
        location = request.query_params.get("location", "default")

        if not card_id:
            return ft.Div("No card ID provided", cls="text-red-400")
            
        try:
            # Convert days to int
            days = int(days)
        except (ValueError, TypeError):
            days = 90
            
        aa_version = None
        if aa_version_param is not None:
            try:
                aa_version = int(aa_version_param)
            except (ValueError, TypeError):
                pass

        try:
            # Get card data for name
            # If aa_version is provided, we should try to get the specific version's data
            # But get_card_id_card_data_lookup defaults to aa_version=0
            # For name lookup, the base card is usually sufficient
            card_data_lookup = get_card_id_card_data_lookup()
            card_data = card_data_lookup.get(card_id)
            card_name = card_data.name if card_data else "Unknown Card"
            
            # Get price development data
            price_data = get_card_price_development_data(
                card_id=card_id,
                days=days,
                include_alt_art=include_alt_art,
                aa_version=aa_version
            )
            
            # Check if we have any price data
            if not price_data.get('eur') and not price_data.get('usd'):
                return ft.Div(
                    ft.P(f"No price history available for {card_name} in the last {days} days.", 
                         cls="text-gray-400 text-center py-8"),
                    cls="bg-gray-800/30 rounded-lg p-4"
                )
            
            # Create the price development chart with unique container ID
            # Include aa_version in ID to allow differentiation when multiple versions of same card are displayed
            return create_price_development_chart(
                container_id=f"price-development-chart-{card_id}-{days}-{aa_version}-{compact}-{location}",
                price_data=price_data,
                card_name=card_name,
                show_x_axis=not compact,
                show_legend=not compact,
            )
            
        except Exception as e:
            return ft.Div(f"Error loading price chart: {str(e)}", cls="text-red-400")

    @rt("/api/card-price-change")
    def get_card_price_change_badge(request: Request):
        card_id = request.query_params.get("card_id")
        if not card_id:
            return ft.Span()
        try:
            days = int(request.query_params.get("days", "90"))
        except (ValueError, TypeError):
            days = 90
        try:
            aa_version = int(request.query_params.get("aa_version", "0"))
        except (ValueError, TypeError):
            aa_version = 0

        try:
            price_data = get_card_price_development_data(card_id, days, aa_version=aa_version)
        except Exception:
            return ft.Span()

        def _calc(prices):
            pts = [p for p in prices if p.get("price") is not None]
            if len(pts) < 2 or not pts[0]["price"]:
                return None, None
            change = pts[-1]["price"] - pts[0]["price"]
            pct = change / pts[0]["price"] * 100
            return change, pct

        def _badge(change, pct, symbol):
            if change is None:
                return ft.Span(
                    f"{symbol} —",
                    style="font-family:'Share Tech Mono',monospace;font-size:.6rem;color:#475569;"
                )
            color = "#10b981" if change >= 0 else "#ef4444"
            sign = "+" if change >= 0 else ""
            return ft.Span(
                f"{sign}{symbol}{abs(change):.2f} ({sign}{pct:.1f}%)",
                style=f"font-family:'Share Tech Mono',monospace;font-size:.6rem;color:{color};"
            )

        eur_change, eur_pct = _calc(price_data.get("eur", []))
        usd_change, usd_pct = _calc(price_data.get("usd", []))

        return ft.Div(
            _badge(eur_change, eur_pct, "€"),
            _badge(usd_change, usd_pct, "$"),
            cls="flex items-center gap-3"
        )

    @rt("/api/sealed-product-price-chart")
    def get_sealed_product_price_chart(request: Request):
        product_id = request.query_params.get("product_id")
        currency_str = request.query_params.get("currency", "eur")
        days_str = request.query_params.get("days", "90")

        if not product_id:
            return ft.Div("No product ID provided", cls="text-red-400")

        try:
            days = int(days_str)
        except (ValueError, TypeError):
            days = 90

        try:
            currency = CardCurrency(currency_str)
        except ValueError:
            currency = CardCurrency.EURO

        symbol = "€" if currency == CardCurrency.EURO else "$"

        try:
            price_data = get_sealed_product_price_history(product_id, currency, days)
            market_data = get_cardnexus_sealed_price_history(product_id, currency, days)
            if not price_data.get('from') and not price_data.get('trend') and not market_data:
                return ft.Div(
                    ft.P(f"No price history available for the last {days} days.",
                         style="font-family:'Barlow',sans-serif; color:#475569; text-align:center; padding:32px 0;"),
                )
            return create_sealed_price_development_chart(
                container_id=f"sealed-price-chart-{product_id}-{days}",
                price_data=price_data,
                symbol=symbol,
                market_data=market_data,
            )
        except Exception as e:
            return ft.Div(f"Error loading price chart: {str(e)}", cls="text-red-400")



