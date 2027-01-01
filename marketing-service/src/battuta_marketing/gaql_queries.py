"""GAQL text the service runs, one public string constant per query.

Rows parse in battuta_marketing.rows, which fills, runs and reads them. Query text lives only here.
"""

ADS = (
    "SELECT ad_group_ad.resource_name, ad_group_ad.ad.id, ad_group_ad.status, ad_group_ad.ad_group "
    "FROM ad_group_ad WHERE ad_group.id = {ad_group_id}"
)


AD_CONTENTS = (
    "SELECT ad_group_ad.resource_name, ad_group_ad.ad.id, ad_group_ad.status, ad_group_ad.ad_group, "
    "ad_group_ad.ad.final_urls, ad_group_ad.ad.responsive_search_ad.headlines, "
    "ad_group_ad.ad.responsive_search_ad.descriptions, ad_group_ad.ad.responsive_search_ad.path1, "
    "ad_group_ad.ad.responsive_search_ad.path2 FROM ad_group_ad WHERE ad_group.id = {ad_group_id}"
)


AD_GROUP_REF = "SELECT ad_group.id, ad_group.status FROM ad_group WHERE ad_group.id = {ad_group_id}"


CAMPAIGN_BUDGET = (
    "SELECT campaign.id, campaign.campaign_budget, campaign_budget.total_amount_micros "
    "FROM campaign WHERE campaign.id = {campaign_id}"
)


CAMPAIGN_METRICS = (
    "SELECT campaign.id, campaign.name, metrics.cost_micros, metrics.clicks, metrics.conversions FROM campaign "
    "WHERE segments.date BETWEEN '{start}' AND '{end}'"
)


CAMPAIGN_REF = "SELECT campaign.id, campaign.name, campaign.status FROM campaign WHERE campaign.id = {campaign_id}"


CAMPAIGN_STATUS = """
    SELECT campaign.id, campaign.name, campaign.status, campaign.start_date_time, campaign.end_date_time,
           campaign_budget.total_amount_micros
    FROM campaign
    WHERE campaign.status != 'REMOVED'
"""


FIND_BY_NAME = "SELECT campaign.id, campaign.name, campaign.status FROM campaign WHERE campaign.name = '{name}'"


KEYWORDS = (
    "SELECT ad_group_criterion.resource_name, ad_group_criterion.keyword.text, "
    "ad_group_criterion.keyword.match_type, ad_group_criterion.status, ad_group_criterion.ad_group "
    "FROM ad_group_criterion WHERE ad_group.id = {ad_group_id}"
)


NEGATIVES = (
    "SELECT campaign_criterion.resource_name, campaign_criterion.negative, campaign_criterion.keyword.text, "
    "campaign_criterion.keyword.match_type FROM campaign_criterion "
    "WHERE campaign.id = {campaign_id} AND campaign_criterion.negative = TRUE"
)


SEARCH_TERMS = (
    "SELECT search_term_view.search_term, search_term_view.status, campaign.id, campaign.name, ad_group.id, "
    "ad_group.name, metrics.clicks, metrics.impressions, metrics.cost_micros, metrics.conversions "
    "FROM search_term_view WHERE segments.date BETWEEN '{start}' AND '{end}' ORDER BY metrics.cost_micros DESC"
)


STATE_AD_GROUPS = (
    "SELECT ad_group.id, ad_group.name, ad_group.status, ad_group.campaign FROM ad_group "
    "WHERE campaign.id = {campaign_id}"
)


STATE_CAMPAIGN = (
    "SELECT campaign.id, campaign.name, campaign.status, campaign.start_date_time, "
    "campaign.end_date_time, campaign.bidding_strategy_type, campaign.target_spend.cpc_bid_ceiling_micros, "
    "campaign.geo_target_type_setting.positive_geo_target_type, campaign_budget.total_amount_micros "
    "FROM campaign WHERE campaign.id = {campaign_id}"
)


STATE_CRITERIA = (
    "SELECT campaign_criterion.campaign, campaign_criterion.location.geo_target_constant, "
    "campaign_criterion.language.language_constant FROM campaign_criterion WHERE campaign.id = {campaign_id}"
)
