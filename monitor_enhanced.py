#!/usr/bin/env python3
"""
Enhanced LLM Usage Monitor with Rich TUI
"""
import argparse
import os
import sys
import json
import time
from datetime import datetime, timedelta
from pathlib import Path
import signal

# Rich imports for enhanced TUI
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn
from rich.table import Table
from rich.layout import Layout
from rich.text import Text
from rich.columns import Columns
from rich import box

# Import existing monitor functionality
import monitor
from data_store import UsageDataStore

console = Console()

class EnhancedMonitor:
    def __init__(self, interval=30, selected_providers=None, data_dir=None):
        self.interval = interval
        self.selected_providers = selected_providers or monitor.PROVIDER_ORDER
        self.running = True
        self.current_view = 'dashboard'  # dashboard, pie, history
        
        # Initialize data store for historical trends
        self.data_store = UsageDataStore(data_dir=data_dir, retention_days=7)
        
        # Setup signal handler for graceful exit
        signal.signal(signal.SIGINT, self.signal_handler)
        
    def signal_handler(self, signum, frame):
        """Handle Ctrl+C gracefully"""
        self.running = False
        console.print("\n[bold yellow]Exiting enhanced monitor...[/bold yellow]")
        
    def create_dashboard(self, snapshot, checked_at):
        """Create enhanced dashboard layout"""
        layout = Layout()
        
        # Header
        header = Panel(
            f"[bold cyan]LLM Usage Monitor[/bold cyan] | [green]{checked_at}[/green] | "
            f"[yellow]Auto-refresh: {self.interval}s[/yellow] | "
            f"[blue]View: {self.current_view}[/blue] | [red]Ctrl+C to exit[/red]",
            box=box.DOUBLE,
            style="bold white on blue"
        )
        
        # Main content area
        content_layout = Layout()
        content_layout.split_row(
            Layout(name="left", ratio=2),
            Layout(name="right", ratio=1)
        )
        
        # Left panel - Usage cards
        left_panel = self.create_usage_cards(snapshot)
        
        # Right panel - Controls and info
        view_names = {
            'dashboard': 'Dashboard',
            'pie': 'Pie Charts',
            'history': 'Historical Trends'
        }
        
        right_panel = Panel(
            "[bold]Controls:[/bold]\n"
            "[green]•[/green] [yellow]d[/yellow] - Dashboard view\n"
            "[green]•[/green] [yellow]p[/yellow] - Pie chart view\n"
            "[green]•[/green] [yellow]h[/yellow] - History view\n"
            "[green]•[/green] [yellow]+[/yellow] - Increase refresh interval\n"
            "[green]•[/green] [yellow]-[/yellow] - Decrease refresh interval\n"
            "[green]•[/green] [yellow]q[/yellow] - Quit\n\n"
            f"[bold]Current View:[/bold] [cyan]{view_names.get(self.current_view, self.current_view)}[/cyan]\n"
            f"[bold]Providers:[/bold] " + ", ".join(self.selected_providers) + "\n"
            f"[bold]Data Points:[/bold] {len(self.data_store.history)}",
            title="Controls & Info",
            box=box.ROUNDED,
            style="dim"
        )
        
        # Combine everything
        layout.split_column(
            Layout(header, size=3),
            Layout(Panel(left_panel, title="Usage Overview", box=box.ROUNDED), name="main"),
            Layout(right_panel, size=12)
        )
        
        return layout
    
    def create_usage_cards(self, snapshot):
        """Create enhanced usage cards with animated progress bars"""
        cards = []
        
        # Claude Card
        if "claude" in self.selected_providers:
            claude_card = self.create_provider_card("Claude Code", snapshot.get("claude", {}), "blue")
            cards.append(claude_card)
        
        # Gemini Card
        if "gemini" in self.selected_providers:
            gemini_card = self.create_provider_card("Gemini CLI", snapshot.get("gemini", {}), "green")
            cards.append(gemini_card)
        
        # OpenAI Card
        if "openai" in self.selected_providers:
            openai_card = self.create_provider_card("OpenAI Codex", snapshot.get("openai", {}), "magenta")
            cards.append(openai_card)
        
        # Kilo Card
        if "kilo" in self.selected_providers:
            kilo_card = self.create_provider_card("Kilo Code", snapshot.get("kilo", {}), "yellow")
            cards.append(kilo_card)
        
        # Copilot Card
        if "copilot" in self.selected_providers:
            copilot_card = self.create_provider_card("GitHub Copilot", snapshot.get("copilot", {}), "cyan")
            cards.append(copilot_card)
        
        return Columns(cards, equal=True, expand=True)
    
    def create_provider_card(self, provider_name, data, color):
        """Create an enhanced card for a provider"""
        if data.get("status") == "ok" or "error" not in data:
            # Success case - show usage
            content = self.create_usage_content(provider_name, data, color)
        else:
            # Error case
            error_msg = data.get("error", "Unknown error")
            details = data.get("details", data.get("hint", ""))
            content = f"[bold {color}]{provider_name}[/bold {color}]\n\n"
            content += f"[red]❌ {error_msg}[/red]\n"
            if details:
                content += f"[dim]{details[:80]}...[/dim]"
        
        return Panel(
            content,
            title=f"[bold]{provider_name}[/bold]",
            border_style=color,
            box=box.ROUNDED,
            padding=(1, 2)
        )
    
    def create_usage_content(self, provider_name, data, color):
        """Create content for a provider card based on provider type"""
        content = ""
        
        if provider_name == "Claude Code":
            content = self.create_claude_content(data, color)
        elif provider_name == "Gemini CLI":
            content = self.create_gemini_content(data, color)
        elif provider_name == "OpenAI Codex":
            content = self.create_openai_content(data, color)
        elif provider_name == "Kilo Code":
            content = self.create_kilo_content(data, color)
        elif provider_name == "GitHub Copilot":
            content = self.create_copilot_content(data, color)
        
        return content
    
    def create_claude_content(self, data, color):
        """Create content for Claude"""
        content = ""
        data_dict = data.get("data", {})
        
        # Create animated progress bars
        for window, label in [("five_hour", "5-Hour"), ("seven_day", "7-Day")]:
            if stats := data_dict.get(window):
                used, reset_at = monitor.extract_usage_stat(stats)
                reset = monitor.format_reset_time(reset_at)
                
                # Create progress bar
                progress_bar = self.create_rich_progress_bar(used, color)
                content += f"[bold]{label}:[/bold]\n{progress_bar} {used:>5.1f}%\n"
                content += f"[dim]Reset: {reset}[/dim]\n\n"
        
        if not content:
            message = data_dict.get("message", "No usage data available")
            content = f"[dim]{message}[/dim]"
        
        return content
    
    def create_gemini_content(self, data, color):
        """Create content for Gemini"""
        content = f"[bold]Tier:[/bold] [cyan]{data.get('tier', 'Unknown')}[/cyan]\n\n"
        
        buckets = data.get("buckets", [])
        # Sort by usage
        rows = []
        for bucket in buckets:
            model = bucket.get("modelId", "unknown").split("/")[-1].replace("_vertex", "")
            rem = monitor.coerce_float(bucket.get("remainingFraction", 0), 0.0)
            rem = min(max(rem, 0.0), 1.0)
            used = monitor.clamp_pct((1 - rem) * 100)
            reset_time = bucket.get("resetTime")
            rows.append((used, model, reset_time))
        
        rows.sort(key=lambda x: x[0], reverse=True)
        
        for used, model, reset_time in rows[:3]:  # Show top 3
            progress_bar = self.create_rich_progress_bar(used, "green")
            reset = monitor.format_reset_time(reset_time)
            content += f"[bold]{model[:15]:<15}[/bold]\n{progress_bar} {used:>5.1f}%\n"
            content += f"[dim]Reset: {reset}[/dim]\n\n"
        
        return content
    
    def create_openai_content(self, data, color):
        """Create content for OpenAI"""
        content = ""
        data_dict = data.get("data", {})
        
        plan = data_dict.get("plan_type", "Unknown")
        content += f"[bold]Plan:[/bold] [cyan]{plan}[/cyan]\n\n"
        
        rl = data_dict.get("rate_limit", {})
        for window, label in [("primary_window", "Primary"), ("secondary_window", "Secondary")]:
            if stats := rl.get(window):
                used = monitor.clamp_pct(monitor.coerce_float(stats.get("used_percent", 0), 0.0))
                secs = stats.get("reset_after_seconds", 0)
                reset = monitor.format_delta(timedelta(seconds=secs))
                
                progress_bar = self.create_rich_progress_bar(used, "magenta")
                used_disp = int(round(used))
                content += f"[bold]{label}:[/bold]\n{progress_bar} {used_disp:>4}%\n"
                content += f"[dim]Reset: {reset}[/dim]\n\n"
        
        return content
    
    def create_kilo_content(self, data, color):
        """Create content for Kilo"""
        content = ""
        
        if data.get("status") == "ok":
            messages = data.get("messages", "0")
            cost = data.get("cost", "0.00")
            
            # Create a simple "progress" visualization for messages
            # Assuming 1000 messages as a rough limit for visualization
            msg_count = monitor.coerce_int(messages, 0)
            msg_pct = min(msg_count / 10, 100)  # Scale for visualization
            
            msg_bar = self.create_rich_progress_bar(msg_pct, "yellow")
            
            content += f"[bold]Last 24h:[/bold]\n"
            content += f"📊 Messages: {messages}\n{msg_bar}\n"
            content += f"💰 Cost: [green]${cost}[/green]\n"
        else:
            content = f"[red]❌ {data.get('error', 'Error')}[/red]\n"
            content += f"[dim]{data.get('details', '')}[/dim]"
        
        return content
    
    def create_copilot_content(self, data, color):
        """Create content for Copilot"""
        content = ""
        
        if data.get("status") == "ok":
            used = monitor.coerce_int(data.get("usage", 0), 0)
            limit = 300  # Assuming Pro limit
            pct = (used / limit) * 100 if limit > 0 else 0
            
            progress_bar = self.create_rich_progress_bar(pct, "cyan")
            
            content += f"[bold]Premium Requests:[/bold]\n"
            content += f"{progress_bar}\n"
            content += f"[bold]{used}/{limit}[/bold] used\n"
            
            if remaining_pct := data.get("remaining_pct"):
                content += f"[dim]{remaining_pct:.1f}% remaining[/dim]\n"
        else:
            content = f"[red]❌ {data.get('error', 'Error')}[/red]\n"
            content += f"[dim]{data.get('details', '')}[/dim]"
        
        return content
    
    def create_rich_progress_bar(self, percentage, color):
        """Create a Rich-style progress bar visualization"""
        percentage = monitor.clamp_pct(percentage)
        width = 20
        filled = int(width * percentage / 100)
        
        # Create colored bar
        bar = "█" * filled + "░" * (width - filled)
        
        # Color based on percentage
        if percentage >= 90:
            bar_color = "red"
        elif percentage >= 70:
            bar_color = "yellow"
        else:
            bar_color = color
        
        return f"[{bar_color}]{bar}[/{bar_color}]"
    
    def create_pie_chart_view(self, snapshot):
        """Create pie chart visualization (simplified ASCII version)"""
        table = Table(title="Usage Distribution", box=box.ROUNDED)
        table.add_column("Provider", style="cyan", no_wrap=True)
        table.add_column("Usage %", style="magenta")
        table.add_column("Visualization", style="green")
        
        # Collect usage data
        provider_usage = {}
        
        # Claude
        if "claude" in self.selected_providers:
            claude = snapshot.get("claude", {})
            if claude.get("status") == "ok":
                data = claude.get("data", {})
                for window in ["five_hour", "seven_day"]:
                    if stats := data.get(window):
                        used, _ = monitor.extract_usage_stat(stats)
                        provider_usage["Claude"] = max(provider_usage.get("Claude", 0), used)
        
        # Gemini - average of buckets
        if "gemini" in self.selected_providers:
            gemini = snapshot.get("gemini", {})
            if gemini.get("status") == "ok":
                buckets = gemini.get("buckets", [])
                if buckets:
                    total_used = 0
                    for bucket in buckets:
                        rem = monitor.coerce_float(bucket.get("remainingFraction", 0), 0.0)
                        rem = min(max(rem, 0.0), 1.0)
                        used = (1 - rem) * 100
                        total_used += used
                    provider_usage["Gemini"] = total_used / len(buckets)
        
        # OpenAI
        if "openai" in self.selected_providers:
            openai = snapshot.get("openai", {})
            if openai.get("status") == "ok":
                data = openai.get("data", {})
                rl = data.get("rate_limit", {})
                if stats := rl.get("primary_window"):
                    used = monitor.clamp_pct(monitor.coerce_float(stats.get("used_percent", 0), 0.0))
                    provider_usage["OpenAI"] = used
        
        # Create pie chart visualization
        for provider, usage in provider_usage.items():
            # Simple pie slice visualization
            slice_size = int(usage / 10)  # Scale for visualization
            pie_slice = "◼" * slice_size + "◻" * (10 - slice_size)
            table.add_row(provider, f"{usage:.1f}%", pie_slice)
        
        return Panel(
            table,
            title="[bold]Pie Chart View[/bold]",
            border_style="green",
            box=box.DOUBLE
        )
    
    def create_history_view(self):
        """Create historical trends view"""
        # Get summary of last 24 hours
        summary = self.data_store.get_usage_summary(hours=24)
        
        if not summary or not summary.get('providers'):
            return Panel(
                "[yellow]No historical data available yet.[/yellow]\n"
                "Data will be collected as the monitor runs.",
                title="[bold]Historical Trends[/bold]",
                border_style="blue",
                box=box.ROUNDED
            )
        
        # Create table for historical trends
        table = Table(title="24-Hour Usage Trends", box=box.ROUNDED)
        table.add_column("Provider", style="cyan")
        table.add_column("Avg %", style="green")
        table.add_column("Max %", style="red")
        table.add_column("Min %", style="blue")
        table.add_column("Trend", style="yellow")
        
        for provider_name, data in summary['providers'].items():
            if data.get('stats'):
                stats = data['stats']
                
                # Determine trend direction
                if stats['count'] >= 2:
                    # Simple trend indicator
                    trend = "→"  # neutral
                    if stats['max'] - stats['min'] > 20:
                        trend = "↗"  # increasing
                    elif stats['max'] - stats['min'] < 5:
                        trend = "↘"  # decreasing
                else:
                    trend = "·"
                
                table.add_row(
                    provider_name,
                    f"{stats['avg']:.1f}",
                    f"{stats['max']:.1f}",
                    f"{stats['min']:.1f}",
                    trend
                )
        
        # Add storage info
        storage_info = self.data_store.get_storage_info()
        info_text = f"[dim]Data points: {storage_info['entries']} | "
        info_text += f"Storage: {storage_info['file_size'] / 1024:.1f} KB[/dim]"
        
        layout = Layout()
        layout.split_column(
            Layout(Panel(table, title="[bold]Historical Trends[/bold]", box=box.DOUBLE)),
            Layout(Panel(info_text, box=box.SIMPLE, style="dim"), size=3)
        )
        
        return layout
    
    def run(self):
        """Main run loop with enhanced TUI"""
        console.clear()
        console.print("[bold green]Starting Enhanced LLM Usage Monitor...[/bold green]")
        
        with Live(auto_refresh=False, console=console, screen=True) as live:
            while self.running:
                try:
                    # Collect data
                    checked_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    snapshot = monitor.collect_usage(self.selected_providers)
                    
                    # Store snapshot for historical trends
                    self.data_store.add_snapshot(snapshot)
                    
                    # Create appropriate view
                    if self.current_view == 'dashboard':
                        display = self.create_dashboard(snapshot, checked_at)
                    elif self.current_view == 'pie':
                        display = self.create_pie_chart_view(snapshot)
                    elif self.current_view == 'history':
                        display = self.create_history_view()
                    else:
                        # Default to dashboard
                        display = self.create_dashboard(snapshot, checked_at)
                    
                    # Update display
                    live.update(display, refresh=True)
                    
                    # Check for keyboard input (non-blocking)
                    # Note: For full keyboard handling, we'd need a more complex setup
                    
                    # Wait for next update
                    for _ in range(self.interval * 10):  # Check 10 times per second
                        if not self.running:
                            break
                        time.sleep(0.1)
                        
                except KeyboardInterrupt:
                    self.running = False
                except Exception as e:
                    console.print(f"[red]Error: {e}[/red]")
                    time.sleep(5)

def main():
    parser = argparse.ArgumentParser(description="Enhanced LLM Usage Monitor with Rich TUI")
    parser.add_argument("--live", action="store_true", help="Enable enhanced live dashboard")
    parser.add_argument("--interval", type=float, default=30, help="Refresh interval in seconds")
    parser.add_argument("--provider", action="append", default=[], help="Limit to provider(s)")
    parser.add_argument("--view", choices=['dashboard', 'pie', 'history'], default='dashboard', 
                       help="Initial view mode")
    parser.add_argument("providers", nargs="*", help="Provider filter")
    
    args = parser.parse_args()
    
    # Normalize providers
    selected, unknown = monitor.normalize_providers(args.provider + args.providers)
    if unknown:
        console.print(f"[red]Unknown provider(s): {', '.join(sorted(set(unknown)))}[/red]")
        console.print(f"[yellow]Valid providers: {', '.join(monitor.PROVIDER_ORDER)}[/yellow]")
        sys.exit(2)
    
    if args.live:
        enhanced_monitor = EnhancedMonitor(interval=max(2, args.interval), selected_providers=selected)
        enhanced_monitor.current_view = args.view
        enhanced_monitor.run()
    else:
        # Fall back to original display for non-live mode
        monitor.display_usage(selected=selected)

if __name__ == "__main__":
    main()