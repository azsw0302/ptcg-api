from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
import requests
from concurrent.futures import ThreadPoolExecutor

app = FastAPI(title="PTCG Card Search API")

# 允许跨域
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- 配置 ---
VALID_SERIES = ['bw', 'xy', 'sm', 'swsh', 'sv', 'me']
MAX_WORKERS = 6

def process_single_card(card_basic_info):
    """获取详情，兼容多类型，返回结构化数据供去重使用"""
    c_id = card_basic_info.get("id", "")
    try:
        url = f"https://api.tcgdex.net/v2/en/cards/{c_id}"
        resp = requests.get(url, timeout=10)
        if resp.status_code != 200:
            return None
            
        data = resp.json()
        
        # 高罕过滤逻辑
        try:
            local_id = int(data.get("localId", 9999))
            set_data = data.get("set", {})
            official_count = set_data.get("cardCount", {}).get("official", 99999)
            if local_id > official_count:
                return None
        except:
            pass

        # 核心信息提取
        category = data.get("category", "Pokemon")
        name = data.get("name", "Unknown")
        set_name = data.get("set", {}).get("name", "Unknown Set")
        
        content_block = ""
        
        # 宝可梦卡
        if category == "Pokemon":
            abilities = [f"{ab.get('name')} (Effect: {ab.get('effect')})" for ab in data.get("abilities", [])]
            abilities_str = " / ".join(abilities) if abilities else "None"
            
            attacks = []
            for atk in data.get("attacks", []):
                dmg = atk.get("damage", "")
                cost = "".join(atk.get("cost", []))
                attacks.append(f"{atk.get('name')} [Dmg:{dmg}, Cost:{cost}] (Effect: {atk.get('effect')})")
            attacks_str = "\n    ".join(attacks) if attacks else "None"
            
            hp = data.get("hp", "-")
            types = ",".join(data.get("types", []))
            
            content_block = (
                f"- **{name}** (Pokemon) [ID:{c_id}] [{types} HP:{hp}]\n"
                f"  - **Set**: {set_name} ({local_id}/{official_count})\n"
                f"  - **Abilities**: {abilities_str}\n"
                f"  - **Attacks**: \n    {attacks_str}"
            )

        # 训练家卡
        elif category == "Trainer":
            trainer_type = data.get("trainerType", "Trainer")
            effect = data.get("effect", "No effect text.")
            content_block = (
                f"- **{name}** ({trainer_type}) [ID:{c_id}]\n"
                f"  - **Set**: {set_name} ({local_id}/{official_count})\n"
                f"  - **Effect**: {effect}"
            )

        # 能量卡
        elif category == "Energy":
            effect = data.get("effect", "Provides Energy.")
            content_block = (
                f"- **{name}** (Energy) [ID:{c_id}]\n"
                f"  - **Set**: {set_name} ({local_id}/{official_count})\n"
                f"  - **Effect**: {effect}"
            )
            
        else:
            content_block = f"- **{name}** ({category}) [ID:{c_id}]"

        return {
            "category": category,
            "name": name,
            "text": content_block
        }

    except Exception:
        return None


@app.get("/")
def root():
    return {"status": "ok", "message": "PTCG Card Search API is running"}


@app.get("/search")
def search_card(card_name: str = Query(..., description="要搜索的卡牌英文名称")):
    """根据卡牌英文名搜索卡牌详细信息"""
    
    url = "https://api.tcgdex.net/v2/en/cards"
    try:
        resp = requests.get(url, params={"name": card_name}, timeout=10)
        resp.raise_for_status()
        cards = resp.json()
        
        # 系列过滤 + Set 分组
        candidates_by_set = {}
        for card in cards:
            c_id = card.get("id", "").lower()
            if not any(c_id.startswith(s) for s in VALID_SERIES):
                continue
                
            set_id = c_id.rsplit('-', 1)[0] if '-' in c_id else "misc"
            
            current_local = 9999
            try: 
                current_local = int(card.get("localId", 9999))
            except: 
                pass
            
            if set_id not in candidates_by_set:
                candidates_by_set[set_id] = (card, current_local)
            else:
                if current_local < candidates_by_set[set_id][1]:
                    candidates_by_set[set_id] = (card, current_local)
        
        unique_cards = [val[0] for val in candidates_by_set.values()]
        
        # 排序逻辑 (新系列优先)
        series_priority = {'sv': 1, 'swsh': 2, 'sm': 3, 'xy': 4, 'bw': 5, 'me': 1.5}
        def get_sort_key(card_obj):
            cid = card_obj.get("id", "").lower()
            for prefix, score in series_priority.items():
                if cid.startswith(prefix): 
                    return score
            return 99
        unique_cards.sort(key=get_sort_key)
        
        target_cards = unique_cards[:12]

        # 并发获取详情
        results_raw = []
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = [executor.submit(process_single_card, c) for c in target_cards]
            for f in futures:
                res = f.result()
                if res:
                    results_raw.append(res)
        
        # 智能去重
        final_texts = []
        seen_generics = set()

        for res in results_raw:
            cat = res['category']
            name = res['name']
            
            if cat == 'Pokemon':
                final_texts.append(res['text'])
            else:
                if name not in seen_generics:
                    final_texts.append(res['text'])
                    seen_generics.add(name)
        
        if not final_texts:
            return {"success": False, "count": 0, "cards_readable": "No valid standard cards found."}

        return {
            "success": True,
            "count": len(final_texts),
            "cards_readable": "\n\n---\n\n".join(final_texts)
        }

    except Exception as e:
        return {"success": False, "error": str(e), "cards_readable": "Search Error."}
