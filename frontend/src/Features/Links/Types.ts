import { Dayjs } from 'dayjs';

export interface LinkDeletedBy {
  deleted_by: string;
  deleted_time: Date;
}

export interface LinkSharedWith {
  _id: string;
  type: 'netid' | 'org';
  org_name?: string;
}

export interface Link {
  _id: string;
  title: string;
  long_url: string;
  domain: string;
  created_time: Date;
  is_expired: boolean;
  expiration_time: Date | null;
  deletion_info: LinkDeletedBy | null;
  deleted?: boolean;
  visits: number;
  unique_visits: number;
  owner:
    | {
        _id: string;
        type: 'netid';
      }
    | {
        _id: string;
        type: 'org';
        org_name: string;
      };
  alias: string;
  may_edit: boolean;
  may_delete?: boolean;
  may_transfer?: boolean;
  is_tracking_pixel_link: boolean;

  editors: LinkSharedWith[];
  viewers: LinkSharedWith[];
}

/**
 * General summary statistics
 * @interface
 */
export interface OverallStats {
  /**
   * The total number of visits to the link
   * @property
   */
  total_visits: number;

  /**
   * The number of unique visits to the link
   * @property
   */
  unique_visits: number;
}

/**
 * Data for one day worth of visits to a link
 * @interface
 */
export interface VisitDatum {
  _id: { year: number; month: number; day: number };
  all_visits: number;
  /** Visitors whose first-ever visit to the link was this day. */
  first_time_visits: number;
  /** Distinct visitors this day. */
  unique_visits: number;
}

/**
 * Time-series visit statistics
 * @property
 */
export interface VisitDateRange {
  start: Dayjs;
  end: Dayjs;
}

export interface VisitStats {
  /**
   * A [[VisitDatum]] for every day in the link's history
   * @property
   */
  visits: VisitDatum[];
}

/**
 * Data for one slice of a pie chart
 * @interface
 */
export interface PieDatum {
  /**
   * The name of the slice
   * @property
   */
  name: string;

  /**
   * The value of the slice
   * @property
   */
  y: number;
}

/**
 * Data pertaining to browsers and referers of visitors
 * @interface
 */
export interface BrowserStats {
  /**
   * Data for the browser name pie chart
   * @property
   */
  browsers: PieDatum[];

  /**
   * Data for the platform name pie chart
   * @property
   */
  platforms: PieDatum[];

  /**
   * Data for the referer pie chart
   * @property
   */
  referers: PieDatum[];
}

/**
 * The final values of the edit link form
 * @interface
 */
export interface EditLinkValues {
  title: string;
  long_url: string;

  /**
   * The new expiration time, or `null` if
   * the expiration time should be cleared.
   * @property
   */
  expiration_time: Dayjs | null;
  owner: {
    _id: string;
    type: 'netid' | 'org';
  };
  alias: string;
}

/**
 * The type of the `set` parameter in the search query.
 * @type
 */
export type SearchSet =
  | { set: 'user' | 'shared' | 'all' }
  | { set: 'org'; org: string };

/**
 * The type of a search query
 * @interface
 */
export interface SearchQuery {
  /**
   * An array that holds query strings
   * @property
   */
  queryString: string;
  alias: string;
  url: string;
  title: string;

  /**
   * The set of links to search (c.f. [[SearchSet]])
   * @property
   */
  set: SearchSet[];

  /**
   * Whether to show expired links
   * @property
   */
  show_expired_links: boolean;

  /** Whether to show deleted links
   * @property
   */
  show_deleted_links: boolean;

  /**
   * The sort order and key
   * @property
   */
  sort: { key: string; order: string };

  /**
   * The beginning of the time range to search
   * @property
   */
  begin_time: Dayjs | null;

  /**
   * The end of the time range to search
   * @property
   */
  end_time: Dayjs | null;

  showType: 'links' | 'tracking_pixels';

  owner: string | null;
}

export const DEFAULT_QUERY: SearchQuery = {
  queryString: '',
  alias: '',
  title: '',
  url: '',
  set: [{ set: 'user' }],
  show_expired_links: false,
  show_deleted_links: false,
  sort: { key: 'relevance', order: 'descending' },
  begin_time: null,
  end_time: null,
  showType: 'links',
  owner: null,
};

export enum StatChart {
  Visits = 'Visits',
  GeoIP = 'GeoIP',
  Browser = 'Browser',
  Platform = 'Platform',
  Referral = 'Referral',
}

export enum StatMap {
  World = 'World',
  UnitedStates = 'United States',
}

export interface MapDatum {
  /**
   * The ISO code (country code or US state code) of the region
   * @property
   */
  code: string;

  /**
   * The value of the variable in the region
   * @property
   */
  value: number;
}

export interface GeoipStats {
  /**
   * Data for US states
   * @property
   */
  us: MapDatum[];

  /**
   * Data for countries
   * @property
   */
  world: MapDatum[];
}

export interface AnonymizedVisit {
  link_id: string;
  alias: string;
  visitor_id: string;
  user_agent: string;
  referer: string;
  state_code: string;
  country_code: string;
  time: string;
}
