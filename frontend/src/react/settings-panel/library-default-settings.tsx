import { t } from '../../i18n';
import { orderLibraries } from '../../library-catalog';
import {
  updateLibraryDefault, type LibraryDefaultPreference, type LibraryDefaultView, type LibrarySortDirection,
} from '../../library-defaults';
import { SORT_DIR_WORDS, sortDirWord } from '../../sort-preferences';
import { LibraryLabel } from '../components/library-label';
import { useLibraryTints } from '../components/library-tint';
import { SelectField } from '../components/select-field';
import { Icon } from './icon';
import type { Choice, SettingsEditorHost } from './settings-panel-api';

const VIEW_OPTIONS = (): readonly Choice[] => [
  ['', t('settings:preferencesPanel.followGlobal'), 'globe'],
  ['catalog', t('settings:preferencesPanel.viewCatalog'), 'layout-grid'],
  ['folders', t('settings:preferencesPanel.viewFolders'), 'folder-open'],
];

export function directionChoicesFor(sortKey: string): readonly Choice[] {
  const descLabel = sortDirWord(sortKey, 'desc') || t('settings:shared.descending');
  const ascLabel = sortDirWord(sortKey, 'asc') || t('settings:shared.ascending');
  return [
    ['desc', descLabel, 'arrow-down'],
    ['asc', ascLabel, 'arrow-up'],
  ];
}

export function LibraryDefaultSettings({ host, epoch, sortOptions }: {
  host: SettingsEditorHost; epoch: number; sortOptions: readonly Choice[];
}) {
  const settings = host.store.value;
  const libraries = orderLibraries(
    [...useLibraryTints({ names: true }).values()].filter(row => row.name),
    settings.libraryOrder ?? [],
    row => row.id,
  );
  if (!libraries.length) return null;

  const viewOptions = VIEW_OPTIONS();
  const librarySortOptions: readonly Choice[] = [
    ['', t('settings:preferencesPanel.followGlobal'), 'globe'],
    ...sortOptions,
  ];
  const defaults = settings.libraryDefaults ?? {};

  const commit = (libraryId: string, patch: Partial<LibraryDefaultPreference>) => {
    settings.libraryDefaults = updateLibraryDefault(settings.libraryDefaults, libraryId, patch);
    host.saveLocal();
    host.changed('libraryDefaults');
  };

  return (
    <section data-setting-block="" id="library-default-settings" aria-labelledby="libraryDefaultsTitle">
      <h4 data-settings-subheading="" id="libraryDefaultsTitle">{t('settings:preferencesPanel.libraryDefaults')}</h4>
      <p data-library-defaults-help="">{t('settings:preferencesPanel.libraryDefaultsHelp')}</p>
      <div data-setting-card="">
        {libraries.map(library => {
          const entry = defaults[library.id];
          const view = entry?.defaultView ?? '';
          const sort = entry?.defaultSort ?? '';
          const directional = Boolean(sort && SORT_DIR_WORDS[sort]);
          const ascending = entry?.defaultSortDirection === 'asc';
          const dirOptions = directional ? directionChoicesFor(sort) : [];
          const dirLabel = directional ? (ascending ? dirOptions[1]![1] : dirOptions[0]![1]) : '';
          return (
            <div key={library.id} data-setting-row="" data-library-default-row={library.id}>
              <div data-library-default-name="">
                <LibraryLabel library={library} />
              </div>
              <div data-library-default-controls="">
                <div data-library-default-field="">
                  <span data-library-default-label="">{t('settings:preferencesPanel.libraryDefaultView')}</span>
                  <SelectField
                    id={`libraryDefaultView-${library.id}`}
                    label={`${library.name} · ${t('settings:preferencesPanel.libraryDefaultView')}`}
                    options={viewOptions}
                    value={view}
                    epoch={epoch}
                    onPick={value => commit(library.id, { defaultView: value as LibraryDefaultView })}
                  />
                </div>
                <div data-library-default-field="">
                  <span data-library-default-label="">{t('settings:preferencesPanel.libraryDefaultSort')}</span>
                  <SelectField
                    id={`libraryDefaultSort-${library.id}`}
                    label={`${library.name} · ${t('settings:preferencesPanel.libraryDefaultSort')}`}
                    options={librarySortOptions}
                    value={sort}
                    epoch={epoch}
                    onPick={value => commit(library.id, { defaultSort: value })}
                  />
                </div>
                {directional ? (
                  <div data-library-default-field="">
                    <span data-library-default-label="">{t('settings:preferencesPanel.libraryDefaultSortDirection')}</span>
                    <SelectField
                      id={`libraryDefaultSortDir-${library.id}`}
                      label={`${library.name} · ${t('settings:preferencesPanel.libraryDefaultSortDirection')}`}
                      options={dirOptions}
                      value={ascending ? 'asc' : 'desc'}
                      epoch={epoch}
                      onPick={value => commit(library.id, { defaultSortDirection: value as LibrarySortDirection })}
                      renderValue={<>
                        <span data-sort-direction-icon="" className={`inline-flex shrink-0 transition-transform duration-200 ${ascending ? 'rotate-180' : ''}`}>
                          <Icon name="arrow-down" />
                        </span>
                        <span data-sort-direction-label="">{dirLabel}</span>
                      </>}
                    />
                  </div>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
