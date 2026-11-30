import { FOLDER_ERROR, validatePatch } from './settings-model'

describe('validatePatch: the folder', () => {
  it('accepts a drive-letter path', () => {
    expect(validatePatch({ output_folder: 'C:\\Users\\maria\\Documents\\Meeting Notes' })).toEqual({})
    expect(validatePatch({ output_folder: 'D:/Meetings' })).toEqual({})
  })

  it('says what is needed, in the backend words, when the path is not a full one', () => {
    expect(FOLDER_ERROR).toBe('Tala needs a full folder path, like C:\\Users\\you\\Documents.')
    expect(validatePatch({ output_folder: 'Documents' })).toEqual({ output_folder: FOLDER_ERROR })
    expect(validatePatch({ output_folder: '   ' })).toEqual({ output_folder: FOLDER_ERROR })
  })

  it('refuses a UNC path and a device path', () => {
    expect(validatePatch({ output_folder: '\\\\server\\share' })).toEqual({ output_folder: FOLDER_ERROR })
    expect(validatePatch({ output_folder: '\\\\?\\C:\\x' })).toEqual({ output_folder: FOLDER_ERROR })
    expect(validatePatch({ output_folder: '\\\\.\\PhysicalDrive0' })).toEqual({ output_folder: FOLDER_ERROR })
  })
})
