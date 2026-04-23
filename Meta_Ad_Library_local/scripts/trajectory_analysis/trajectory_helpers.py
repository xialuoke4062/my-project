"""
Helper functions for trajectory analysis.
Focuses on longitudinal style evolution of influencers vs brands using CLIP embeddings.
"""

import json
import numpy as np
import pandas as pd
from pathlib import Path
from datetime import datetime
from tqdm.auto import tqdm
from concurrent.futures import ThreadPoolExecutor, as_completed
from sklearn.decomposition import PCA
from scipy.spatial.distance import cosine
import warnings
warnings.filterwarnings('ignore')

# ============================================================
# DATA LOADING FUNCTIONS (reused from analysis_helpers)
# ============================================================

def load_bright_data(bright_data_dir, account_id):
    """Load Instagram post data."""
    file_path = bright_data_dir / f"{account_id}.json"
    return json.load(open(file_path, encoding='utf-8')) if file_path.exists() else None


def load_clip_embedding(clip_dir, account_id, shortcode):
    """Load CLIP embedding."""
    emb_path = clip_dir / account_id / shortcode / "average.npy"
    return np.load(emb_path) if emb_path.exists() else None


def load_text_embeddings(text_emb_dir, account_id):
    """Load all text embeddings for an entity from parquet.

    Returns:
        dict mapping shortcode -> np.ndarray, or None if file not found.
    """
    parquet_path = text_emb_dir / f"{account_id}.parquet"
    if not parquet_path.exists():
        return None
    df = pd.read_parquet(parquet_path)
    return {row['shortcode']: np.array(row['embedding'], dtype=np.float32)
            for _, row in df.iterrows()}


def parse_date(date_str):
    """Parse ISO date string."""
    try:
        return datetime.strptime(date_str[:10], "%Y-%m-%d") if date_str else None
    except:
        return None


def cosine_distance(a, b):
    """Compute cosine distance between two vectors (1 - cosine_similarity)."""
    dot = np.dot(a, b)
    norm_a = np.linalg.norm(a)
    norm_b = np.linalg.norm(b)
    if norm_a == 0 or norm_b == 0:
        return np.nan
    return 1 - (dot / (norm_a * norm_b))


# ============================================================
# BUILD TRAJECTORY DATA
# ============================================================

def build_entity_posts(entity_id, bright_data_dir, clip_dir, min_post_date=None):
    """Build post data for a single entity (influencer or brand).
    
    Returns:
        DataFrame with columns: post_date, shortcode, embedding, is_paid_partnership, partner_username
        Sorted by post_date ascending.
    """
    bright_data = load_bright_data(bright_data_dir, entity_id)
    if not bright_data:
        return None
    
    posts = bright_data if isinstance(bright_data, list) else bright_data.get('posts', [])
    if not posts:
        return None
    
    rows = []
    for post in posts:
        shortcode = post.get('shortcode')
        date_posted = post.get('date_posted')
        likes = post.get('likes')
        
        if not shortcode or not date_posted:
            continue
        
        post_date = parse_date(date_posted)
        if not post_date:
            continue
        if min_post_date and post_date < min_post_date:
            continue
        
        embedding = load_clip_embedding(clip_dir, entity_id, shortcode)
        if embedding is None:
            continue
        
        is_paid = post.get('is_paid_partnership', False)
        
        # Extract partner username
        partner_username = None
        if is_paid:
            partnership_details = post.get('partnership_details')
            if partnership_details and isinstance(partnership_details, dict):
                candidate = partnership_details.get('username')
                if candidate != entity_id:
                    partner_username = candidate
                else:
                    partner_username = post.get('user_posted')
        
        rows.append({
            'post_date': post_date,
            'shortcode': shortcode,
            'embedding': embedding,
            'is_paid_partnership': is_paid,
            'partner_username': partner_username,
            'likes': likes,
            'num_comments': post.get('num_comments', 0),
        })
    
    if not rows:
        return None
    
    df = pd.DataFrame(rows).sort_values('post_date').reset_index(drop=True)
    df['entity_id'] = entity_id
    return df


def build_entity_posts_text(entity_id, bright_data_dir, text_emb_dir, min_post_date=None):
    """Build post data for a single entity using text embeddings.

    Same structure as build_entity_posts but reads from parquet text embeddings.
    """
    bright_data = load_bright_data(bright_data_dir, entity_id)
    if not bright_data:
        return None

    posts = bright_data if isinstance(bright_data, list) else bright_data.get('posts', [])
    if not posts:
        return None

    emb_map = load_text_embeddings(text_emb_dir, entity_id)
    if not emb_map:
        return None

    rows = []
    for post in posts:
        shortcode = post.get('shortcode')
        date_posted = post.get('date_posted')
        likes = post.get('likes')

        if not shortcode or not date_posted:
            continue

        post_date = parse_date(date_posted)
        if not post_date:
            continue
        if min_post_date and post_date < min_post_date:
            continue

        embedding = emb_map.get(shortcode)
        if embedding is None:
            continue

        is_paid = post.get('is_paid_partnership', False)
        partner_username = None
        if is_paid:
            partnership_details = post.get('partnership_details')
            if partnership_details and isinstance(partnership_details, dict):
                candidate = partnership_details.get('username')
                if candidate != entity_id:
                    partner_username = candidate
                else:
                    partner_username = post.get('user_posted')

        rows.append({
            'post_date': post_date,
            'shortcode': shortcode,
            'embedding': embedding,
            'is_paid_partnership': is_paid,
            'partner_username': partner_username,
            'likes': likes,
            'num_comments': post.get('num_comments', 0),
        })

    if not rows:
        return None

    df = pd.DataFrame(rows).sort_values('post_date').reset_index(drop=True)
    df['entity_id'] = entity_id
    return df


def load_all_entities_text(bright_data_dir, text_emb_dir, entity_type_map,
                           min_post_date=None, n_workers=8, entity_types=None):
    """Load all entities using text embeddings (parallel to load_all_entities)."""
    all_accounts = [f.stem for f in bright_data_dir.glob("*.json")]

    if entity_types:
        accounts = [acc for acc in all_accounts if entity_type_map.get(acc) in entity_types]
    else:
        accounts = all_accounts

    print(f"Loading {len(accounts)} entities (text embeddings)...")

    datasets = []
    with ThreadPoolExecutor(max_workers=n_workers) as executor:
        futures = {
            executor.submit(build_entity_posts_text, acc, bright_data_dir, text_emb_dir, min_post_date): acc
            for acc in accounts
        }

        for future in tqdm(as_completed(futures), total=len(futures)):
            try:
                df = future.result()
                if df is not None:
                    datasets.append(df)
            except:
                pass

    if not datasets:
        return None

    result = pd.concat(datasets, ignore_index=True)
    result['entity_type'] = result['entity_id'].map(entity_type_map)
    return result


def load_all_entities(bright_data_dir, clip_dir, entity_type_map, min_post_date=None,
                      n_workers=8, entity_types=None):
    """Load all entities of specified types.
    
    Args:
        entity_types: List of entity types to include (e.g., ['creator', 'brand']). If None, load all.
    """
    all_accounts = [f.stem for f in bright_data_dir.glob("*.json")]
    
    if entity_types:
        accounts = [acc for acc in all_accounts if entity_type_map.get(acc) in entity_types]
    else:
        accounts = all_accounts
    
    print(f"Loading {len(accounts)} entities...")
    
    datasets = []
    with ThreadPoolExecutor(max_workers=n_workers) as executor:
        futures = {
            executor.submit(build_entity_posts, acc, bright_data_dir, clip_dir, min_post_date): acc 
            for acc in accounts
        }
        
        for future in tqdm(as_completed(futures), total=len(futures)):
            try:
                df = future.result()
                if df is not None:
                    datasets.append(df)
            except:
                pass
    
    if not datasets:
        return None
    
    result = pd.concat(datasets, ignore_index=True)
    result['entity_type'] = result['entity_id'].map(entity_type_map)
    return result


# ============================================================
# TRAJECTORY STATISTICS
# ============================================================

def compute_rolling_mean_embedding(embeddings, window_size=5):
    """Compute rolling mean embedding over a window."""
    n = len(embeddings)
    if n < window_size:
        return [np.mean(embeddings[:i+1], axis=0) if i > 0 else embeddings[0] for i in range(n)]
    
    result = []
    for i in range(n):
        start = max(0, i - window_size + 1)
        result.append(np.mean(embeddings[start:i+1], axis=0))
    return result


def compute_entity_trajectory_stats(df_entity):
    """Compute trajectory statistics for a single entity.
    
    Returns dict with:
        - mean_embedding: overall centroid
        - std_distance: average distance from centroid (style consistency)
        - trajectory_length: total cumulative distance traveled
        - n_posts: number of posts
        - date_range: (first_date, last_date)
        - monthly_variance: variance in embeddings per month
    """
    embeddings = np.array(list(df_entity['embedding'].values))
    dates = df_entity['post_date'].values
    
    if len(embeddings) < 2:
        return None
    
    # Centroid and spread
    centroid = np.mean(embeddings, axis=0)
    distances_to_centroid = [cosine_distance(e, centroid) for e in embeddings]
    
    # Sequential trajectory length (cumulative style drift)
    trajectory_length = sum(
        cosine_distance(embeddings[i], embeddings[i+1]) 
        for i in range(len(embeddings)-1)
    )
    
    # Month-by-month variance
    df_entity = df_entity.copy()
    df_entity['year_month'] = pd.to_datetime(df_entity['post_date']).dt.to_period('M')
    
    monthly_vars = []
    for ym, group in df_entity.groupby('year_month'):
        if len(group) >= 2:
            embs = np.array(list(group['embedding'].values))
            month_centroid = np.mean(embs, axis=0)
            month_dists = [cosine_distance(e, month_centroid) for e in embs]
            monthly_vars.append(np.var(month_dists))
    
    return {
        'mean_embedding': centroid,
        'mean_distance_to_centroid': np.nanmean(distances_to_centroid),
        'std_distance_to_centroid': np.nanstd(distances_to_centroid),
        'trajectory_length': trajectory_length,
        'avg_step_size': trajectory_length / (len(embeddings) - 1),
        'n_posts': len(embeddings),
        'first_post': pd.Timestamp(dates.min()),
        'last_post': pd.Timestamp(dates.max()),
        'monthly_variance_mean': np.mean(monthly_vars) if monthly_vars else np.nan,
    }


def compute_all_trajectory_stats(df_all, min_posts=10):
    """Compute trajectory stats for all entities."""
    stats = []
    for entity_id, group in tqdm(df_all.groupby('entity_id'), desc="Computing trajectory stats"):
        if len(group) < min_posts:
            continue
        entity_stats = compute_entity_trajectory_stats(group)
        if entity_stats:
            entity_stats['entity_id'] = entity_id
            entity_stats['entity_type'] = group['entity_type'].iloc[0]
            stats.append(entity_stats)
    
    return pd.DataFrame(stats)


# ============================================================
# DISTANCE TO FOCAL ENTITY
# ============================================================

def compute_distance_to_focal(df_all, focal_entity_id, min_posts=5):
    """Compute distance from each post to a focal entity's centroid.
    
    Args:
        df_all: DataFrame with all posts
        focal_entity_id: The entity to measure distance to (e.g., a brand)
        min_posts: Minimum posts required for focal entity
    
    Returns:
        DataFrame with distance_to_focal column added
    """
    focal_posts = df_all[df_all['entity_id'] == focal_entity_id]
    if len(focal_posts) < min_posts:
        return None
    
    focal_embeddings = np.array(list(focal_posts['embedding'].values))
    focal_centroid = np.mean(focal_embeddings, axis=0)
    
    df_result = df_all.copy()
    df_result['distance_to_focal'] = df_result['embedding'].apply(
        lambda e: cosine_distance(e, focal_centroid)
    )
    df_result['focal_entity'] = focal_entity_id
    
    return df_result


def compute_rolling_distance_to_focal(df_entity, focal_centroid, window_size=5):
    """Compute rolling average distance to a focal entity's centroid."""
    distances = [cosine_distance(e, focal_centroid) for e in df_entity['embedding'].values]
    
    rolling_distances = []
    for i in range(len(distances)):
        start = max(0, i - window_size + 1)
        rolling_distances.append(np.nanmean(distances[start:i+1]))
    
    return rolling_distances


# ============================================================
# CAREER PHASE ANALYSIS
# ============================================================

def identify_first_sponsorship(df_entity):
    """Identify the first sponsorship date for an entity."""
    sponsored = df_entity[df_entity['is_paid_partnership'] == True]
    if len(sponsored) == 0:
        return None
    return sponsored['post_date'].min()


def split_by_career_phase(df_entity, n_phases=3):
    """Split entity's posts into career phases based on post count.
    
    Args:
        df_entity: DataFrame of posts for a single entity, sorted by date
        n_phases: Number of equal phases to split into
    
    Returns:
        DataFrame with 'career_phase' column (0, 1, 2, ...)
    """
    df = df_entity.copy().sort_values('post_date').reset_index(drop=True)
    n = len(df)
    phase_size = n // n_phases
    
    phases = []
    for i in range(n):
        phase = min(i // phase_size, n_phases - 1) if phase_size > 0 else 0
        phases.append(phase)
    
    df['career_phase'] = phases
    return df


def compute_phase_stats(df_entity_with_phases):
    """Compute statistics for each career phase."""
    stats = []
    for phase, group in df_entity_with_phases.groupby('career_phase'):
        embeddings = np.array(list(group['embedding'].values))
        if len(embeddings) < 2:
            continue
        
        centroid = np.mean(embeddings, axis=0)
        distances = [cosine_distance(e, centroid) for e in embeddings]
        
        stats.append({
            'career_phase': phase,
            'n_posts': len(group),
            'mean_distance_to_centroid': np.nanmean(distances),
            'std_distance_to_centroid': np.nanstd(distances),
            'n_sponsored': group['is_paid_partnership'].sum(),
            'sponsored_ratio': group['is_paid_partnership'].mean(),
            'first_date': group['post_date'].min(),
            'last_date': group['post_date'].max(),
            'centroid': centroid,
        })
    
    return pd.DataFrame(stats)


# ============================================================
# DIMENSIONALITY REDUCTION FOR VISUALIZATION
# ============================================================

def fit_pca_on_embeddings(df_all, n_components=2):
    """Fit PCA on all embeddings for visualization."""
    embeddings = np.array(list(df_all['embedding'].values))
    pca = PCA(n_components=n_components)
    pca.fit(embeddings)
    return pca


def transform_embeddings(df, pca):
    """Transform embeddings to PCA space."""
    embeddings = np.array(list(df['embedding'].values))
    transformed = pca.transform(embeddings)
    df = df.copy()
    for i in range(transformed.shape[1]):
        df[f'pc{i+1}'] = transformed[:, i]
    return df


# ============================================================
# TRAJECTORY TYPE CLASSIFICATION
# ============================================================

def classify_influencer_trajectory(df_influencer, focal_centroid, threshold_close=0.15, threshold_far=0.25):
    """Classify influencer's trajectory relative to a brand.
    
    Types:
        - 'consistently_aligned': Always close to brand
        - 'consistently_misaligned': Always far from brand
        - 'converging': Starts far, moves closer
        - 'diverging': Starts close, moves away
        - 'oscillating': No clear trend
    
    Returns:
        dict with classification and supporting metrics
    """
    df = df_influencer.copy().sort_values('post_date').reset_index(drop=True)
    distances = [cosine_distance(e, focal_centroid) for e in df['embedding'].values]
    
    n = len(distances)
    if n < 4:
        return {'type': 'insufficient_data', 'n_posts': n}
    
    # Split into halves
    first_half = distances[:n//2]
    second_half = distances[n//2:]
    
    mean_first = np.nanmean(first_half)
    mean_second = np.nanmean(second_half)
    overall_mean = np.nanmean(distances)
    
    # Classify
    if overall_mean < threshold_close:
        traj_type = 'consistently_aligned'
    elif overall_mean > threshold_far:
        traj_type = 'consistently_misaligned'
    elif mean_second < mean_first - 0.03:  # Moved closer by at least 0.03
        traj_type = 'converging'
    elif mean_second > mean_first + 0.03:  # Moved away by at least 0.03
        traj_type = 'diverging'
    else:
        traj_type = 'oscillating'
    
    return {
        'type': traj_type,
        'mean_distance': overall_mean,
        'mean_first_half': mean_first,
        'mean_second_half': mean_second,
        'distance_change': mean_second - mean_first,
        'std_distance': np.nanstd(distances),
        'n_posts': n,
    }
