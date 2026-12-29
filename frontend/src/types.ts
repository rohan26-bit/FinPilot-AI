// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  default_currency: string;
  timezone: string;
}

export interface CategoryItem {
  id: string;
  slug: string;
  name: string;
  kind: 'income' | 'expense' | 'both';
  is_system: boolean;
}

export interface TransactionItem {
  id: string;
  tx_type: 'income' | 'expense' | 'refund';
  amount_paise: number;
  amount_inr_formatted: string;
  currency: string;
  category_slug: string;
  category_name: string;
  occurred_on: string;
  occurred_at: string;
  merchant: string;
  description: string;
  associated_transaction_id: string | null;
  source: string;
  version: number;
}

export interface PaginatedTransactions {
  items: TransactionItem[];
  total_count: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface BudgetItem {
  id: string;
  month: string;
  category_slug: string;
  category_name: string;
  limit_paise: number;
  limit_inr_formatted: string;
  gross_spent_paise: number;
  refund_paise: number;
  net_spent_paise: number;
  net_spent_inr_formatted: string;
  remaining_paise: number;
  remaining_inr_formatted: string;
  utilization_pct: string;
  status: 'under_budget' | 'near_limit' | 'over_budget';
  notes: string;
  version: number;
}

export interface BudgetSummary {
  month: string;
  total_limit_paise: number;
  total_limit_inr_formatted: string;
  total_budgeted_net_spent_paise: number;
  total_budgeted_net_spent_inr_formatted: string;
  total_remaining_paise: number;
  total_remaining_inr_formatted: string;
  budgets: BudgetItem[];
  unbudgeted_categories: Array<{
    category_slug: string;
    category_name: string;
    net_spent_paise: number;
    net_spent_inr_formatted: string;
  }>;
}

export interface CategoryBreakdown {
  category_slug: string;
  category_name: string;
  gross_expense_paise: number;
  refund_paise: number;
  net_expense_paise: number;
  net_expense_inr_formatted: string;
  share_pct: string | null;
  transaction_count: number;
}

export interface MonthlyExpenses {
  month: string;
  currency: string;
  timezone: string;
  total_income_paise: number;
  total_income_inr_formatted: string;
  gross_expense_paise: number;
  gross_expense_inr_formatted: string;
  total_refund_paise: number;
  total_refund_inr_formatted: string;
  net_expense_paise: number;
  net_expense_inr_formatted: string;
  net_balance_paise: number;
  net_balance_inr_formatted: string;
  savings_rate_pct: string | null;
  transaction_count: number;
  highest_category: CategoryBreakdown | null;
  categories: CategoryBreakdown[];
}

export interface MonthComparison {
  month_a: string;
  month_b: string;
  month_a_has_data?: boolean;
  month_b_has_data?: boolean;
  month_a_income_paise?: number;
  month_b_income_paise?: number;
  month_a_refund_paise?: number;
  month_b_refund_paise?: number;
  month_a_net_expense_paise: number;
  month_a_net_expense_inr_formatted: string;
  month_b_net_expense_paise: number;
  month_b_net_expense_inr_formatted: string;
  difference_paise: number;
  difference_inr_formatted: string;
  percentage_change: string | null;
  change_status: string;
  month_a_savings_paise?: number;
  month_a_savings_inr_formatted?: string;
  month_b_savings_paise?: number;
  month_b_savings_inr_formatted?: string;
  savings_difference_paise?: number;
  savings_difference_inr_formatted?: string;
  savings_percentage_change?: string | null;
  savings_change_status?: string;
  is_partial_month_b?: boolean;
  month_b_days_elapsed?: number;
  month_a_calendar_days?: number;
  month_b_calendar_days?: number;
  comparison_period_note?: string;
  mtd_equivalent?: {
    days_compared: number;
    month_a_cutoff_day: number;
    month_b_cutoff_day: number;
    month_a_net_expense_paise: number;
    month_a_net_expense_inr_formatted: string;
    month_b_net_expense_paise: number;
    month_b_net_expense_inr_formatted: string;
    expense_percentage_change: string | null;
    expense_change_status: string;
    month_a_savings_paise: number;
    month_b_savings_paise: number;
    savings_percentage_change: string | null;
    savings_change_status: string;
  } | null;
  category_deltas: Array<{
    category_slug: string;
    category_name: string;
    month_a_net_paise: number;
    month_a_inr_formatted: string;
    month_b_net_paise: number;
    month_b_inr_formatted: string;
    difference_paise: number;
    difference_inr_formatted: string;
    percentage_change: string | null;
    change_status: string;
  }>;
}

export interface DashboardPayload {
  month: string;
  previous_month: string;
  monthly_summary: MonthlyExpenses;
  budget_summary: BudgetSummary;
  recent_transactions: TransactionItem[];
  comparison: MonthComparison;
  overview_metrics?: OverviewMetrics;
  upcoming_recurring?: {
    days_ahead: number;
    as_of_date: string;
    upcoming_count: number;
    estimated_total_paise: number;
    estimated_total_inr_formatted: string;
    upcoming: RecurringCandidate[];
    notice: string;
  };
  budget_alerts?: AlertsPayload;
  unusual_summary?: UnusualPayload;
}

export interface ProposedAction {
  approval_id: string;
  operation_id: string;
  server_name: string;
  tool_name: string;
  action_type: string;
  summary: string;
  parameters: Record<string, unknown>;
  target_record_id: string | null;
  target_version: number | null;
  status: 'pending' | 'confirmed' | 'cancelled' | 'executed' | 'expired';
  transport?: string;
  expires_at: string;
  created_at: string;
}

export interface MCPToolTrace {
  kind: string;
  server_name: string;
  tool_name: string;
  qualified_name: string;
  transport?: string;
  status?: string;
  step_order?: number;
  error?: string;
  latency_ms: number;
  arguments: Record<string, unknown>;
  result: Record<string, unknown>;
}

export interface AssistantChatResponse {
  reply: string;
  status: string;
  proposals: ProposedAction[];
  tool_traces: MCPToolTrace[];
  fallback_used: boolean;
  fallback_reason: string | null;
  grounded_override?: boolean;
  latency_ms: number;
}

export interface MonthlyReport {
  month: string;
  currency: string;
  timezone: string;
  summary: {
    total_income_paise: number;
    total_income_inr_formatted: string;
    gross_expense_paise: number;
    gross_expense_inr_formatted: string;
    total_refund_paise: number;
    total_refund_inr_formatted: string;
    net_expense_paise: number;
    net_expense_inr_formatted: string;
    net_balance_paise: number;
    net_balance_inr_formatted: string;
    savings_rate_pct: string | null;
    transaction_count: number;
    average_daily_paise: number;
    average_daily_inr_formatted: string;
    average_denominator_days: number;
    average_denominator_type: string;
  };
  categories: CategoryBreakdown[];
  budget_comparisons: Array<{
    category_slug: string;
    category_name: string;
    limit_paise: number;
    limit_inr_formatted: string;
    net_spent_paise: number;
    net_spent_inr_formatted: string;
    remaining_paise: number;
    remaining_inr_formatted: string;
    utilization_pct: string;
    status: string;
  }>;
  unusual_expenses: {
    sufficient_history: boolean;
    notice: string | null;
    items: Array<{
      transaction_id: string;
      occurred_on: string;
      category_name: string;
      merchant: string;
      amount_paise: number;
      amount_inr_formatted: string;
      reason: string;
    }>;
  };
}

export interface ReceiptDuplicateMatch {
  reason: string;
  transaction_id: string | null;
  invoice_id?: string;
  occurred_on?: string;
  merchant?: string;
  amount_inr_formatted?: string;
  message: string;
}

export interface ReceiptDuplicateInfo {
  has_exact_duplicate: boolean;
  has_possible_duplicate: boolean;
  exact_matches: ReceiptDuplicateMatch[];
  possible_matches: ReceiptDuplicateMatch[];
}

export interface ReceiptDraft {
  id: string;
  content_sha256: string;
  file_kind: 'jpeg' | 'png' | 'webp' | 'pdf';
  page_count: number;
  status: 'draft' | 'confirmed' | 'cancelled' | 'expired';
  merchant: string;
  normalized_merchant: string;
  occurred_on: string | null;
  occurred_time: string | null;
  amount_paise: number | null;
  amount_inr: string | null;
  amount_inr_formatted: string | null;
  currency: string;
  tax_paise: number | null;
  tax_inr_formatted: string | null;
  invoice_id: string;
  suggested_category_slug: string;
  category_explanation: string;
  extraction_method: string;
  field_status: Record<string, string>;
  evidence: Record<string, string>;
  warnings: string[];
  ocr_text_excerpt: string;
  linked_transaction_id: string | null;
  expires_at: string;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface CategorySuggestion {
  category_slug: string;
  category_name: string;
  source: string;
  explanation: string;
  normalized_merchant: string;
  ambiguous: boolean;
  alternatives: string[];
}

export interface RecurringCandidate {
  candidate_key: string;
  merchant: string;
  normalized_merchant: string;
  category_slug: string;
  category_name: string;
  frequency: 'weekly' | 'monthly' | 'quarterly';
  kind: string;
  is_subscription: boolean;
  is_variable: boolean;
  is_estimate: boolean;
  typical_amount_paise: number;
  typical_amount_inr_formatted: string;
  monthly_equivalent_paise: number;
  monthly_equivalent_inr_formatted: string;
  last_amount_paise: number;
  last_amount_inr_formatted: string;
  last_observed_date: string;
  estimated_next_date: string;
  estimated_next_range: string;
  occurrence_count: number;
  missing_cycles: number;
  confidence_label: 'high' | 'medium' | 'low';
  explanation: string;
  amount_changed_recently: boolean;
  supporting_dates: string[];
  feedback_status: string | null;
}

export interface RecurringPayload {
  candidates: RecurringCandidate[];
  active_count: number;
  subscription_count: number;
  estimated_monthly_total_paise: number;
  estimated_monthly_total_inr_formatted: string;
  notice: string;
}

export interface UnusualFinding {
  finding_key: string;
  finding_type: 'large_expense' | 'category_spike' | 'recurring_price_change' | 'potential_duplicate';
  finding_scope?: 'transaction' | 'monthly';
  transaction_id: string | null;
  occurred_on: string | null;
  period_label?: string;
  month: string;
  category_slug: string;
  category_name: string;
  merchant: string;
  amount_paise: number;
  amount_inr_formatted: string;
  gross_amount_paise?: number;
  gross_amount_inr_formatted?: string;
  refund_amount_paise?: number;
  refund_amount_inr_formatted?: string;
  net_amount_paise?: number;
  net_amount_inr_formatted?: string;
  amount_basis?: string;
  baseline_paise: number | null;
  baseline_inr_formatted: string | null;
  threshold_paise: number | null;
  threshold_inr_formatted: string | null;
  peer_count: number;
  method: string;
  review_priority: string;
  reason: string;
  disclaimer: string;
  acknowledgement_status: string | null;
}

export interface UnusualPayload {
  month_filter: string | null;
  lookback_days: number;
  evaluated_expense_count: number;
  insufficient_history_count: number;
  method: string;
  sufficient_history: boolean;
  notice: string;
  flagged_count: number;
  transaction_findings_count?: number;
  monthly_findings_count?: number;
  latest_transaction_finding?: UnusualFinding | null;
  flagged_transactions: UnusualFinding[];
}

export interface BudgetAlertItem {
  id: string;
  budget_id: string | null;
  category_slug: string;
  category_name: string;
  month: string;
  threshold_type: 'warning' | 'limit_reached' | 'overrun';
  threshold_pct: number;
  cycle_epoch: number;
  utilization_pct: string;
  limit_paise: number;
  limit_inr_formatted: string;
  spent_paise: number;
  spent_inr_formatted: string;
  message: string;
  status: 'active' | 'acknowledged' | 'dismissed' | 'resolved';
  is_read: boolean;
  created_at: string;
  updated_at: string;
}

export interface BudgetAlertPref {
  id?: string;
  category_slug: string | null;
  category_name?: string;
  warning_threshold_pct: number;
  limit_threshold_pct: number;
  overrun_enabled: boolean;
  enabled: boolean;
  version?: number;
}

export interface AlertsPayload {
  month: string | null;
  unread_count: number;
  active_count: number;
  alerts: BudgetAlertItem[];
}

export interface MonthlyTrendPoint {
  month: string;
  total_income_paise: number;
  total_income_inr_formatted: string;
  gross_expense_paise: number;
  gross_expense_inr_formatted: string;
  total_refund_paise: number;
  total_refund_inr_formatted: string;
  net_expense_paise: number;
  net_expense_inr_formatted: string;
  net_savings_paise: number;
  net_savings_inr_formatted: string;
  savings_rate_pct: string | null;
  transaction_count: number;
}

export interface OverviewMetrics {
  currency: string;
  timezone: string;
  focal_month: string;
  lifetime_recorded_balance_paise: number;
  lifetime_recorded_balance_inr_formatted: string;
  lifetime_income_paise: number;
  lifetime_income_inr_formatted: string;
  lifetime_net_expense_paise: number;
  lifetime_net_expense_inr_formatted: string;
  lifetime_transaction_count: number;
  recorded_balance_note: string;
  available_months: string[];
  monthly_series: MonthlyTrendPoint[];
}

export interface DailySpendingPayload {
  period: string;
  currency: string;
  total_net_expense_paise: number;
  days: Array<{
    date: string;
    day: number;
    income_paise: number;
    gross_expense_paise: number;
    refund_paise: number;
    net_expense_paise: number;
    net_expense_inr_formatted: string;
    transaction_count: number;
  }>;
}

export interface MerchantRankingsPayload {
  period: string;
  currency: string;
  total_merchants: number;
  merchants: Array<{
    merchant: string;
    category_name: string;
    gross_expense_paise: number;
    refund_paise: number;
    net_expense_paise: number;
    net_expense_inr_formatted: string;
    transaction_count: number;
    share_pct: string;
  }>;
}

export interface CanonicalReport {
  schema_version: string;
  month: string;
  previous_month: string;
  currency: string;
  timezone: string;
  generated_at_ist: string;
  user: { display_name: string; email: string };
  data_disclaimer: string;
  summary: MonthlyReport['summary'] & {
    lifetime_recorded_balance_paise: number;
    lifetime_recorded_balance_inr_formatted: string;
    recorded_balance_note: string;
  };
  comparison: MonthComparison;
  categories: CategoryBreakdown[];
  budgets: {
    total_limit_paise: number;
    total_limit_inr_formatted: string;
    total_budgeted_net_spent_paise: number;
    total_budgeted_net_spent_inr_formatted: string;
    total_remaining_paise: number;
    total_remaining_inr_formatted: string;
    items: BudgetItem[];
    unbudgeted_categories: CategoryBreakdown[];
  };
  trends: MonthlyTrendPoint[];
  available_months: string[];
  recurring: {
    note: string;
    estimated_monthly_total_paise: number;
    estimated_monthly_total_inr_formatted: string;
    candidates: RecurringCandidate[];
  };
  unusual: {
    method: string;
    notice: string;
    insufficient_history_count: number;
    items: UnusualFinding[];
  };
  transactions: TransactionItem[];
}

export interface ActivityItem {
  id: string;
  created_at: string;
  component: string;
  event_type: string;
  label: string;
  summary?: string;
  resource_type: string | null;
  outcome: string;
  details: Record<string, unknown>;
}

export interface ActivityPayload {
  items: ActivityItem[];
  total_count: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ActiveSessionsPayload {
  sessions: Array<{
    id: string;
    is_current: boolean;
    created_at: string;
    expires_at: string;
    browser?: string;
    os?: string;
    device_label?: string;
    user_agent: string;
  }>;
  active_count: number;
}
