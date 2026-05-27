import os
import re
import glob
import pandas as pd

try:
    import pdfplumber
except ImportError:
    print("錯誤：未安裝 'pdfplumber' 套件。請執行： pip install pdfplumber")
    exit()

def get_tx_date(date_str, statement_year, statement_month, statement_day):
    """
    將交易日/入帳日 (MM/DD) 轉換為 (YYYY/MM/DD)
    邏輯：若 (月, 日) 大於結帳日的 (月, 日)，說明此交易發生在結帳日相對於當前年份的前一年
    """
    if not date_str or '/' not in date_str:
        return date_str
    try:
        parts = date_str.split('/')
        tx_month = int(parts[0])
        tx_day = int(parts[1])
        
        # 若交易月日大於結帳月日，則判定為前一年
        if (tx_month, tx_day) > (statement_month, statement_day):
            tx_year = statement_year - 1
        else:
            tx_year = statement_year
            
        return f"{tx_year}/{date_str}"
    except Exception:
        return date_str

def process_pdf(pdf_path):
    print(f"\n" + "="*50)
    print(f"📄 正在讀取並處理: {os.path.basename(pdf_path)}")
    
    raw_text = ""
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    raw_text += text + "\n"
    except Exception as e:
        print(f"⚠️ 警告: 開啟或讀取 PDF 失敗，錯誤訊息：{e}。已跳過。")
        return None

    if not raw_text.strip():
        print(f"⚠️ 警告: 無法讀取文字內容。已跳過。")
        return None

    # 2. 動態尋找帳單年份與月份
    bill_year = 2026
    bill_month = 1
    year_match = re.search(r'(\d+)年(\d+)月\s*信用卡帳單', raw_text)
    if year_match:
        bill_year = int(year_match.group(1)) + 1911
        bill_month = int(year_match.group(2))
        
    billing_period = f"{bill_year}/{bill_month:02d}" # 產出如 2025/01

    # 計算對帳單產生日 (statement date) 的預設年與月
    statement_year = bill_year
    statement_month = bill_month + 1
    if statement_month > 12:
        statement_month = 1
        statement_year += 1
    
    # 嘗試從 PDF 前 2000 字中精確提取符合 statement_year 和 statement_month 的結帳日
    statement_day = 13  # 預設防呆值
    date_matches = re.findall(r'\b(\d{3})/(\d{2})/(\d{2})\b', raw_text[:2000])
    for y_str, m_str, d_str in date_matches:
        y = int(y_str) + 1911
        m = int(m_str)
        d = int(d_str)
        if y == statement_year and m == statement_month:
            statement_day = d
            break

    # 3. 抓取 PDF 宣告的「本期總金額」
    pdf_declared_total_amt = 0
    total_match = re.search(r'本期應繳總金額\s*([,\d]+)元', raw_text)
    if total_match:
        pdf_declared_total_amt = int(total_match.group(1).replace(',', ''))
    else:
        total_match = re.search(r'本期合計：\s*[A-Za-z]{3}\s*([,\d]+)', raw_text)
        if total_match:
            pdf_declared_total_amt = int(total_match.group(1).replace(',', ''))

    # 4. 解析明細
    columns = ['消費日', '入帳日', '消費明細', '消費地', '外幣折算日', '幣別', '外幣金額', '繳款幣別', '繳款金額', '行動支付']
    cards_data = {}
    fee_lines = []
    current_card = None
    calculated_total_amt_from_details = 0

    state = "HEADER"
    lines_to_parse = raw_text.split('\n')

    for line in lines_to_parse:
        line = line.strip()
        if not line: continue
        
        if "本期費用明細" in line:
            state = "FEES"
            continue
        elif "本期消費明細" in line:
            state = "TRANSACTIONS"
            continue

        if state == "FEES":
            if re.match(r'^\d{2}/\d{2}\s+\d{2}/\d{2}', line):
                parts = re.split(r'\s+', line)
                currency_index = -1
                for i in range(len(parts)-1, 1, -1):
                    if re.match(r'^[A-Z]{3}$', parts[i]) and i + 1 < len(parts) and re.match(r'^[-\d,]+$', parts[i+1]):
                        currency_index = i
                        break
                
                if currency_index != -1:
                    desc = " ".join(parts[2:currency_index])
                    if "e point折抵消費" in desc or "紅利點數兌換刷卡金" in desc or "紅利點數折抵消費" in desc or "紅利點數折抵信用卡帳單" in desc or "紅利點數兌換金" in desc:
                        continue
                    
                    currency = parts[currency_index]
                    amount_num = int(parts[currency_index + 1].replace(',', ''))
                    fee_lines.append({"d1": parts[0], "d2": parts[1], "desc": desc, "curr": currency, "amt": amount_num})
            continue

        if state == "TRANSACTIONS":
            if line.startswith("卡號："):
                current_card = line.replace("卡號：", "").strip()
                cards_data[current_card] = []
                continue

            if ("消費日 入帳日 消費明細" in line or "繳款幣別 上期未繳餘額" in line or "本期費用明細" in line):
                continue

            epoint_match = re.search(r'^(\d{2}/\d{2})\s+(\d{2}/\d{2})\s+(使用e point\s*\d+點折現金)(\d+)元\s*$', line)
            bonus_cash_match = re.search(r'^(\d{2}/\d{2})\s+(\d{2}/\d{2})\s+(使用紅利點數\s*\d+點折現金)(\d+)元\s*$', line)
            bonus_card_match = re.search(r'^(\d{2}/\d{2})\s+(\d{2}/\d{2})\s+(紅利\s*\d+點換刷卡金)(\d+)元\s*$', line)
            
            discount_match = epoint_match or bonus_cash_match or bonus_card_match
            if discount_match and current_card:
                date1_str, date2_str = discount_match.group(1), discount_match.group(2)
                amt_num = -int(discount_match.group(4))
                desc = discount_match.group(3) + discount_match.group(4) + "元" 
                
                date1_fmt = get_tx_date(date1_str, statement_year, statement_month, statement_day)
                date2_fmt = get_tx_date(date2_str, statement_year, statement_month, statement_day)
                row = [date1_fmt, date2_fmt, desc, "", "", "", "", "TWD", amt_num, ""]
                cards_data[current_card].append(row)
                calculated_total_amt_from_details += amt_num
                continue

            installment_match = re.search(r'^(\d{2}/\d{2})\s+(\d{2}/\d{2})\s+(.+?)\s+(分\d+期之第\d+期)\s+([A-Z]{3})\s+([,\d]+)\s+([A-Z]{3})\s+([,\d]+)\s*$', line)
            if installment_match and current_card:
                date1_str, date2_str = installment_match.group(1), installment_match.group(2)
                desc_full = f"{installment_match.group(3)} {installment_match.group(4)}"
                foreign_currency, foreign_amount = installment_match.group(5), int(installment_match.group(6).replace(',', ''))
                payment_currency, payment_amount = installment_match.group(7), int(installment_match.group(8).replace(',', ''))
                
                date1_fmt = get_tx_date(date1_str, statement_year, statement_month, statement_day)
                date2_fmt = get_tx_date(date2_str, statement_year, statement_month, statement_day)
                row = [date1_fmt, date2_fmt, desc_full, "", "", foreign_currency, foreign_amount, payment_currency, payment_amount, ""]
                cards_data[current_card].append(row)
                calculated_total_amt_from_details += payment_amount
                continue

            if re.match(r'^\d{2}/\d{2}\s+\d{2}/\d{2}', line) and current_card:
                parts = re.split(r'\s+', line)
                currency_index = -1
                for i in range(len(parts)-1, 1, -1):
                    if re.match(r'^[A-Z]{3}$', parts[i]) and i + 1 < len(parts) and re.match(r'^[-\d,]+$', parts[i+1]):
                        currency_index = i
                        break
                if currency_index != -1:
                    desc, currency = " ".join(parts[2:currency_index]), parts[currency_index]
                    amount_num = int(parts[currency_index + 1].replace(',', ''))
                    
                    date1_fmt = get_tx_date(parts[0], statement_year, statement_month, statement_day)
                    date2_fmt = get_tx_date(parts[1], statement_year, statement_month, statement_day)
                    row = [date1_fmt, date2_fmt, desc, "", "", "", "", currency, amount_num, ""]
                    cards_data[current_card].append(row)
                    calculated_total_amt_from_details += amount_num

    # 智能歸屬
    other_fees_key = "其他費用與折抵"
    has_unassigned_fees = False

    for fee in fee_lines:
        assigned = False
        date1_fmt = get_tx_date(fee['d1'], statement_year, statement_month, statement_day)
        date2_fmt = get_tx_date(fee['d2'], statement_year, statement_month, statement_day)
        row = [date1_fmt, date2_fmt, fee['desc'], "", "", "", "", fee['curr'], fee['amt'], ""]

        desc_lower = fee['desc'].lower().replace('ｕｂｅａｒ', 'ubear').replace(' ', '')
        if "ubear" in desc_lower:
            for card_key in cards_data:
                if "ubear" in card_key.lower().replace('ｕｂｅａｒ', 'ubear').replace(' ', ''):
                    cards_data[card_key].append(row)
                    assigned = True
                    break

        elif "商務御璽" in fee['desc']:
            for card_key in cards_data:
                if "商務御璽" in card_key:
                    cards_data[card_key].append(row)
                    assigned = True
                    break

        elif "交通違規罰款手續費" in fee['desc']:
            for card_key, rows in cards_data.items():
                if card_key == other_fees_key: continue
                for r in rows:
                    if r[0] == date1_fmt and "裁決所" in r[2]:
                        cards_data[card_key].append(row)
                        assigned = True
                        break
                if assigned: break

        elif "燃料費手續費" in fee['desc']:
            for card_key, rows in cards_data.items():
                if card_key == other_fees_key: continue
                for r in rows:
                    if r[0] == date1_fmt and "燃料費" in r[2]:
                        cards_data[card_key].append(row)
                        assigned = True
                        break
                if assigned: break

        if not assigned:
            if other_fees_key not in cards_data:
                cards_data[other_fees_key] = []
            cards_data[other_fees_key].append(row)
            if fee['amt'] != 0:
                has_unassigned_fees = True
            
        calculated_total_amt_from_details += fee['amt']

    print(f"\n🔍 【自動對帳結果 for {os.path.basename(pdf_path)}】")
    if pdf_declared_total_amt == calculated_total_amt_from_details:
        print("✅ 驗證成功！明細加總與帳單總額完全一致。")
    else:
        print(f"❌ 警告：金額不一致！差異為 {pdf_declared_total_amt - calculated_total_amt_from_details} 元。")
        print("    可能原因：明細漏抓、特殊費用未處理，請開啟表格與原始 PDF 檢查。")

    if has_unassigned_fees:
        print("⚠️ 提醒：本帳單包含「無法歸類特定卡號之費用/折抵」，單月檔名將標註 _warning。")

    # 單月輸出邏輯 (不干擾年度總表，直接覆蓋同名舊檔)
    base_name = os.path.splitext(os.path.basename(pdf_path))[0]
    if has_unassigned_fees:
        base_name += "_warning"
    dir_name = os.path.dirname(pdf_path) or "."
    output_filename = os.path.join(dir_name, f"{base_name}.xlsx")

    with pd.ExcelWriter(output_filename, engine="openpyxl") as writer:
        summary_data = []
        card_count = 0
        
        for card_name, data in cards_data.items():
            if not data: continue
            sheet_name = re.sub(r'[\\/*?:\[\]]', '', card_name.split('（')[0][:30])
            total_row_idx = len(data) + 2
            formula_link = f"='{sheet_name}'!I{total_row_idx}"
            summary_data.append([card_name, formula_link])
            card_count += 1
            
            sum_formula = f"=SUM(I2:I{total_row_idx - 1})"
            # 建立寫入用的拷貝，避免污染要傳給總表的原始資料
            write_data = data + [["", "", "【本期金額加總】", "", "", "", "", "TWD", sum_formula, ""]]
            pd.DataFrame(write_data, columns=columns).to_excel(writer, sheet_name=sheet_name, index=False)

        summary_data.append(["", ""]) 
        total_sum_formula = f"=SUM(B2:B{card_count + 1})" if card_count > 0 else 0
        summary_data.append(["全帳單加總", total_sum_formula])
        summary_data.append(["pdf讀取總帳單", pdf_declared_total_amt])
        
        if pdf_declared_total_amt != calculated_total_amt_from_details:
            summary_data.append(["系統警告", f"⚠️ 金額不符！差異 {pdf_declared_total_amt - calculated_total_amt_from_details} 元"])
        if has_unassigned_fees:
            summary_data.append(["💡 特殊狀況提醒", "⚠️ 包含無法歸屬特定卡號的減項/費用，已移至『其他費用與折抵』頁籤。"])

        pd.DataFrame(summary_data, columns=['信用卡卡號/項目', '總金額 (公式連結)']).to_excel(writer, sheet_name="總帳單彙總", index=False)

    print(f"✅ 單月檔案產出： {output_filename}")
    
    # 回傳給年度總表使用的資料包
    return {
        "period": billing_period,
        "total_amt": pdf_declared_total_amt,
        "cards_data": cards_data
    }

# ===============================================
# 年度總匯表更新引擎
# ===============================================
def update_master_file(all_parsed_results, output_dir):
    # 鎖定絕對路徑：確保年度總表一定跟 PDF 在同一個資料夾！
    master_file = os.path.join(output_dir, "ESUN_CreditCard_Master.xlsx")
    
    print(f"\n" + "="*50)
    print(f"📊 開始建立 / 更新年度總表: {master_file}")

    overview_dict = {} 
    master_cards_df = {} 

    try:
        # 1. 如果年度總表已存在，讀取舊有資料
        if os.path.exists(master_file):
            try:
                xls = pd.ExcelFile(master_file)
                for sheet in xls.sheet_names:
                    df = pd.read_excel(xls, sheet_name=sheet)
                    # 強制將所有讀取進來的日期欄位轉為字串，避免新舊資料排序時型態衝突
                    if '消費日' in df.columns:
                        df['消費日'] = df['消費日'].astype(str)
                    if '帳單月份' in df.columns:
                        df['帳單月份'] = df['帳單月份'].astype(str)

                    if sheet == "年度總表":
                        for _, row in df.iterrows():
                            period = str(row['帳單月份'])
                            overview_dict[period] = {"total_amt": row.get('本月帳單總額', 0), "cards": {}}
                            for col in df.columns:
                                if col not in ['帳單月份', '本月帳單總額'] and pd.notna(row[col]):
                                    overview_dict[period]["cards"][col] = row[col]
                    else:
                        master_cards_df[sheet] = df
            except Exception as e:
                print(f"⚠️ 無法讀取舊有的 {master_file}，將直接覆蓋建立新表。(錯誤: {e})")

        # 2. 合併新舊資料
        columns = ['帳單月份', '消費日', '入帳日', '消費明細', '消費地', '外幣折算日', '幣別', '外幣金額', '繳款幣別', '繳款金額', '行動支付']

        for res in all_parsed_results:
            period = res['period']
            total_amt = res['total_amt']
            cards_data = res['cards_data']

            if period not in overview_dict:
                overview_dict[period] = {"total_amt": total_amt, "cards": {}}
            else:
                overview_dict[period]["total_amt"] = total_amt # 更新總額

            for card_name, rows in cards_data.items():
                if not rows: continue

                # 計算該月該卡的總計
                card_sum = sum(r[8] for r in rows)
                overview_dict[period]["cards"][card_name] = card_sum

                # 使用簡化卡號作為 Sheet 命名
                sheet_name = re.sub(r'[\\/*?:\[\]]', '', card_name.split('（')[0][:30])

                # 加上「帳單月份」欄位
                new_rows = [[period] + r for r in rows]
                new_df = pd.DataFrame(new_rows, columns=columns)

                if sheet_name not in master_cards_df:
                    master_cards_df[sheet_name] = new_df
                else:
                    old_df = master_cards_df[sheet_name]
                    if '帳單月份' in old_df.columns:
                        old_period_df = old_df[old_df['帳單月份'] == period]
                        
                        # 防呆機制：若已存在同月份紀錄，比對總額是否有差異
                        if not old_period_df.empty:
                            old_sum = old_period_df['繳款金額'].sum()
                            if old_sum != card_sum:
                                print(f"⚠️ [年度總表警告] 發現 {period} 的 {sheet_name} 金額有差異 (舊紀錄: {old_sum}, 新解析: {card_sum})，已用最新資料覆蓋！")
                            # 移除舊的當月資料
                            old_df = old_df[old_df['帳單月份'] != period]
                        
                        master_cards_df[sheet_name] = pd.concat([old_df, new_df], ignore_index=True)
                    else:
                        master_cards_df[sheet_name] = pd.concat([old_df, new_df], ignore_index=True)

        # 3. 寫入年度總表 Excel
        with pd.ExcelWriter(master_file, engine="openpyxl") as writer:
            
            # --- 處理 第一頁 (年度總表) ---
            overview_rows = []
            for p, d in overview_dict.items():
                r = {'帳單月份': p, '本月帳單總額': d['total_amt']}
                r.update(d['cards'])
                overview_rows.append(r)
            
            if overview_rows:
                df_overview = pd.DataFrame(overview_rows)
                df_overview.sort_values('帳單月份', ascending=False, inplace=True)
                df_overview.fillna(0, inplace=True) # 沒有消費的月份補 0
                
                # 欄位重新排序
                cols = df_overview.columns.tolist()
                cols.remove('帳單月份')
                cols.remove('本月帳單總額')
                if '其他費用與折抵' in cols:
                    cols.remove('其他費用與折抵')
                    cols.append('其他費用與折抵') # 確保其他費用排在最後
                final_cols = ['帳單月份', '本月帳單總額'] + cols
                df_overview = df_overview[final_cols]
                
                df_overview.to_excel(writer, sheet_name="年度總表", index=False)

            # --- 處理 後續各卡號明細 Sheet ---
            for sheet_name, df in master_cards_df.items():
                if '帳單月份' in df.columns and '消費日' in df.columns:
                    # 強制轉字串再排序，避免 pandas 型態報錯
                    df['帳單月份'] = df['帳單月份'].astype(str)
                    df['消費日'] = df['消費日'].astype(str)
                    df.sort_values(by=['帳單月份', '消費日'], ascending=[False, False], inplace=True)
                df.to_excel(writer, sheet_name=sheet_name, index=False)

        print(f"🎉 年度總表已成功更新！請查看： {master_file}")

    except Exception as e:
        print(f"❌ 嚴重錯誤：年度總表生成失敗！錯誤訊息：{e}")


if __name__ == "__main__":
    current_dir = os.getcwd()
    pdf_files = glob.glob(os.path.join(current_dir, "*.pdf"))
    
    if not pdf_files:
        print("❌ 當前資料夾找不到任何 PDF 檔案！")
    else:
        print(f"📂 在 {current_dir} 找到 {len(pdf_files)} 個 PDF 檔案，開始處理...")
        
        all_parsed_results = []
        for f in pdf_files:
            res = process_pdf(f)
            if res:
                all_parsed_results.append(res)
        
        # 當所有單月帳單都解析完畢後，執行年度總表更新 (傳入 current_dir)
        if all_parsed_results:
            update_master_file(all_parsed_results, current_dir)
            
        print("\n🎉 全部處理完畢！請直接用 LibreOffice Calc / Excel 開啟檔案。")