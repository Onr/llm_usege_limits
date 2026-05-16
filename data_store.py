#!/usr/bin/env python3
"""
Data persistence module for LLM usage history
"""
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Any, Optional
import gzip

class UsageDataStore:
    """Store and retrieve historical usage data"""
    
    def __init__(self, data_dir: Optional[str] = None, retention_days: int = 7):
        """
        Initialize data store
        
        Args:
            data_dir: Directory to store data files (default: ~/.llm_usage_history)
            retention_days: Number of days to keep historical data
        """
        if data_dir is None:
            data_dir = os.path.expanduser("~/.llm_usage_history")
        
        self.data_dir = Path(data_dir)
        self.retention_days = retention_days
        self.data_file = self.data_dir / "usage_history.json.gz"
        
        # Create data directory if it doesn't exist
        self.data_dir.mkdir(parents=True, exist_ok=True)
        
        # Load existing data
        self.history = self._load_history()
        
    def _load_history(self) -> List[Dict[str, Any]]:
        """Load historical data from file"""
        if not self.data_file.exists():
            return []
        
        try:
            with gzip.open(self.data_file, 'rt', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
                else:
                    return []
        except (json.JSONDecodeError, OSError, EOFError) as e:
            print(f"Warning: Could not load history file: {e}")
            return []
    
    def _save_history(self):
        """Save historical data to file"""
        try:
            # Clean old data before saving
            self._clean_old_data()
            
            # Save with compression
            with gzip.open(self.data_file, 'wt', encoding='utf-8') as f:
                json.dump(self.history, f, indent=2)
        except OSError as e:
            print(f"Error saving history: {e}")
    
    def _clean_old_data(self):
        """Remove data older than retention period"""
        cutoff_time = datetime.now() - timedelta(days=self.retention_days)
        
        # Filter out old entries
        self.history = [
            entry for entry in self.history
            if datetime.fromisoformat(entry['timestamp']) >= cutoff_time
        ]
    
    def add_snapshot(self, snapshot: Dict[str, Any], timestamp: Optional[datetime] = None):
        """
        Add a usage snapshot to history
        
        Args:
            snapshot: Usage data from monitor.collect_usage()
            timestamp: When the snapshot was taken (default: now)
        """
        if timestamp is None:
            timestamp = datetime.now()
        
        # Extract key metrics from snapshot
        entry = {
            'timestamp': timestamp.isoformat(),
            'providers': {}
        }
        
        # Process each provider
        for provider_name, provider_data in snapshot.items():
            if provider_data.get('status') == 'ok' or 'error' not in provider_data:
                entry['providers'][provider_name] = self._extract_provider_metrics(provider_name, provider_data)
            else:
                entry['providers'][provider_name] = {
                    'error': provider_data.get('error'),
                    'details': provider_data.get('details', provider_data.get('hint', ''))
                }
        
        # Add to history
        self.history.append(entry)
        
        # Save to disk
        self._save_history()
    
    def _extract_provider_metrics(self, provider_name: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Extract key metrics from provider data"""
        metrics = {'status': 'ok'}
        
        if provider_name == 'claude':
            data_dict = data.get('data', {})
            for window in ['five_hour', 'seven_day']:
                if stats := data_dict.get(window):
                    used, reset_at = self._extract_usage_stat(stats)
                    metrics[window] = {
                        'used_percent': used,
                        'reset_at': reset_at
                    }
        
        elif provider_name == 'gemini':
            metrics['tier'] = data.get('tier', 'Unknown')
            buckets = data.get('buckets', [])
            bucket_metrics = []
            for bucket in buckets:
                model = bucket.get('modelId', 'unknown').split('/')[-1]
                rem = self._coerce_float(bucket.get('remainingFraction', 0), 0.0)
                rem = min(max(rem, 0.0), 1.0)
                used = (1 - rem) * 100
                bucket_metrics.append({
                    'model': model,
                    'used_percent': used,
                    'reset_time': bucket.get('resetTime')
                })
            metrics['buckets'] = bucket_metrics
        
        elif provider_name == 'openai':
            data_dict = data.get('data', {})
            metrics['plan'] = data_dict.get('plan_type', 'Unknown')
            rl = data_dict.get('rate_limit', {})
            for window in ['primary_window', 'secondary_window']:
                if stats := rl.get(window):
                    used = self._coerce_float(stats.get('used_percent', 0), 0.0)
                    metrics[window] = {
                        'used_percent': used,
                        'reset_seconds': stats.get('reset_after_seconds', 0)
                    }
        
        elif provider_name == 'kilo':
            if data.get('status') == 'ok':
                metrics['messages'] = data.get('messages', '0')
                metrics['cost'] = data.get('cost', '0.00')
        
        elif provider_name == 'copilot':
            if data.get('status') == 'ok':
                metrics['usage'] = data.get('usage', 0)
                if 'remaining_pct' in data:
                    metrics['remaining_pct'] = data['remaining_pct']
        
        return metrics
    
    def _extract_usage_stat(self, stats: Dict[str, Any]) -> tuple[float, Optional[str]]:
        """Extract usage percentage and reset time from stats"""
        used = stats.get("utilization")
        if used is None:
            used = stats.get("percentage")
            used = self._coerce_float(used, 0.0)
            if used <= 1.0:
                used *= 100
        else:
            used = self._coerce_float(used, 0.0)
        
        reset_at = stats.get("resets_at") or stats.get("reset_at")
        return used, reset_at
    
    def _coerce_float(self, value, default=0.0) -> float:
        """Coerce a value to float"""
        if value is None or isinstance(value, bool):
            return default
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                return float(value.strip().replace(',', ''))
            except ValueError:
                return default
        try:
            return float(value)
        except (ValueError, TypeError):
            return default
    
    def get_history(self, hours: Optional[int] = None, days: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Get historical data within a time range
        
        Args:
            hours: Number of hours to look back
            days: Number of days to look back
        
        Returns:
            List of historical entries within the time range
        """
        if hours is not None:
            cutoff = datetime.now() - timedelta(hours=hours)
        elif days is not None:
            cutoff = datetime.now() - timedelta(days=days)
        else:
            # Return all data (after cleaning)
            self._clean_old_data()
            return self.history
        
        return [
            entry for entry in self.history
            if datetime.fromisoformat(entry['timestamp']) >= cutoff
        ]
    
    def get_provider_history(self, provider_name: str, **kwargs) -> List[Dict[str, Any]]:
        """
        Get historical data for a specific provider
        
        Args:
            provider_name: Name of the provider
            **kwargs: Passed to get_history()
        
        Returns:
            List of provider metrics over time
        """
        history = self.get_history(**kwargs)
        provider_history = []
        
        for entry in history:
            if provider_name in entry['providers']:
                provider_data = entry['providers'][provider_name]
                if provider_data.get('status') == 'ok':
                    provider_history.append({
                        'timestamp': entry['timestamp'],
                        'metrics': provider_data
                    })
        
        return provider_history
    
    def get_usage_summary(self, **kwargs) -> Dict[str, Any]:
        """
        Get summary statistics for all providers
        
        Args:
            **kwargs: Passed to get_history()
        
        Returns:
            Summary statistics including averages, highs, lows
        """
        history = self.get_history(**kwargs)
        if not history:
            return {}
        
        summary = {
            'time_range': {
                'start': history[0]['timestamp'],
                'end': history[-1]['timestamp'],
                'entries': len(history)
            },
            'providers': {}
        }
        
        # Collect data for each provider
        for entry in history:
            for provider_name, provider_data in entry['providers'].items():
                if provider_name not in summary['providers']:
                    summary['providers'][provider_name] = {
                        'entries': 0,
                        'usage_values': []
                    }
                
                if provider_data.get('status') == 'ok':
                    summary['providers'][provider_name]['entries'] += 1
                    
                    # Extract usage values
                    usage = self._extract_provider_usage(provider_name, provider_data)
                    if usage is not None:
                        summary['providers'][provider_name]['usage_values'].append(usage)
        
        # Calculate statistics
        for provider_name, data in summary['providers'].items():
            if data['usage_values']:
                values = data['usage_values']
                data['stats'] = {
                    'avg': sum(values) / len(values),
                    'max': max(values),
                    'min': min(values),
                    'count': len(values)
                }
            else:
                data['stats'] = None
        
        return summary
    
    def _extract_provider_usage(self, provider_name: str, provider_data: Dict[str, Any]) -> Optional[float]:
        """Extract a single usage percentage from provider data"""
        if provider_name == 'claude':
            # Use five_hour window if available, otherwise seven_day
            for window in ['five_hour', 'seven_day']:
                if window in provider_data:
                    return provider_data[window]['used_percent']
        
        elif provider_name == 'gemini':
            # Average of bucket usage
            buckets = provider_data.get('buckets', [])
            if buckets:
                total = sum(bucket['used_percent'] for bucket in buckets)
                return total / len(buckets)
        
        elif provider_name == 'openai':
            # Use primary window
            if 'primary_window' in provider_data:
                return provider_data['primary_window']['used_percent']
        
        elif provider_name == 'copilot':
            if 'usage' in provider_data:
                usage = self._coerce_float(provider_data['usage'], 0)
                # Convert to percentage (assuming 300 limit)
                return (usage / 300) * 100 if usage > 0 else 0
        
        return None
    
    def clear_history(self):
        """Clear all historical data"""
        self.history = []
        self._save_history()
    
    def get_storage_info(self) -> Dict[str, Any]:
        """Get information about data storage"""
        return {
            'data_dir': str(self.data_dir),
            'data_file': str(self.data_file),
            'entries': len(self.history),
            'retention_days': self.retention_days,
            'file_size': self.data_file.stat().st_size if self.data_file.exists() else 0
        }